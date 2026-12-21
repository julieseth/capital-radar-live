# Phase 3: the 13F pipeline as a scheduled Cloud Run job, its data bucket,
# and alerts.
#
# - The job (`capital-radar cloud-run`) keeps its database and publishes the
#   site's data in the bucket. Terraform owns its configuration; the deploy
#   workflow (.github/workflows/deploy-pipeline.yml) owns which image runs.
# - Cloud Scheduler starts it every morning (daily index) and every 2 hours
#   (latest-filings feed). The job itself decides whether an intraday run has
#   work: only on weekdays in filing season. Otherwise it stops in seconds.
# - Secrets are created and filled by infra/bootstrap/phase3.sh, so their
#   values never pass through Terraform or its state. Terraform only lets the
#   job read them.

locals {
  pipeline_image_repo = "${var.region}-docker.pkg.dev/${var.project_id}/${google_artifact_registry_repository.pipeline.repository_id}"
  pipeline_secrets    = { SEC_USER_AGENT = "sec-user-agent", OPENFIGI_API_KEY = "openfigi-api-key" }
  job_filter          = "resource.type=\"cloud_run_job\" AND resource.labels.job_name=\"${google_cloud_run_v2_job.pipeline.name}\""
}

# -- data ---------------------------------------------------------------------

resource "google_storage_bucket" "data" {
  name                        = "${var.project_id}-data"
  location                    = var.region
  storage_class               = "STANDARD"
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced" # the website reads it as its service account
  force_destroy               = false

  versioning {
    enabled = false # releases are already immutable; the job deletes unused ones weekly
  }
}

resource "google_storage_bucket_iam_member" "pipeline_writes_data" {
  bucket = google_storage_bucket.data.name
  role   = "roles/storage.objectAdmin"
  member = "serviceAccount:${google_service_account.pipeline_runtime.email}"
}

resource "google_storage_bucket_iam_member" "web_reads_data" {
  bucket = google_storage_bucket.data.name
  role   = "roles/storage.objectViewer"
  member = "serviceAccount:${google_service_account.web_runtime.email}"
}

data "google_secret_manager_secret" "pipeline" {
  for_each  = local.pipeline_secrets
  secret_id = each.value
}

resource "google_secret_manager_secret_iam_member" "pipeline_reads_secrets" {
  for_each  = data.google_secret_manager_secret.pipeline
  secret_id = each.value.id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.pipeline_runtime.email}"
}

# -- the job --------------------------------------------------------------------

resource "google_artifact_registry_repository" "pipeline" {
  repository_id = "pipeline"
  location      = var.region
  format        = "DOCKER"
  description   = "Capital Radar Live pipeline images"

  cleanup_policy_dry_run = false
  cleanup_policies {
    id     = "keep-newest-3"
    action = "KEEP"
    most_recent_versions {
      keep_count = 3
    }
  }
  cleanup_policies {
    id     = "delete-older"
    action = "DELETE"
    condition {
      tag_state  = "ANY"
      older_than = "86400s"
    }
  }
}

# Identity the job runs as: the data bucket and its two secrets, nothing else.
resource "google_service_account" "pipeline_runtime" {
  account_id   = "pipeline-runtime"
  display_name = "Pipeline runtime (Cloud Run job)"
}

resource "google_cloud_run_v2_job" "pipeline" {
  name                = "pipeline"
  location            = var.region
  deletion_protection = false

  template {
    task_count = 1

    template {
      service_account = google_service_account.pipeline_runtime.email
      timeout         = "3600s"
      max_retries     = 0 # a failure alerts instead; the next scheduled run catches up

      containers {
        # Google's sample job until the first deploy-pipeline run.
        image = "us-docker.pkg.dev/cloudrun/container/job:latest"
        args  = ["cloud-run", "--mode", "daily"]

        env {
          name  = "DATA_BUCKET"
          value = "gs://${google_storage_bucket.data.name}"
        }
        env {
          # Scratch space: Cloud Run's disk is memory, counted in the limit below.
          name  = "DATA_DIR"
          value = "/tmp/work"
        }
        env {
          name  = "QUARTERS"
          value = "5"
        }
        env {
          name  = "LOG_FORMAT"
          value = "json"
        }
        dynamic "env" {
          for_each = local.pipeline_secrets
          content {
            name = env.key
            value_source {
              secret_key_ref {
                secret  = data.google_secret_manager_secret.pipeline[env.key].secret_id
                version = "latest"
              }
            }
          }
        }

        resources {
          limits = {
            cpu    = "1"
            memory = "2Gi"
          }
        }
      }
    }
  }

  depends_on = [google_secret_manager_secret_iam_member.pipeline_reads_secrets]

  lifecycle {
    ignore_changes = [
      template[0].template[0].containers[0].image,
      client,
      client_version,
    ]
  }
}

# -- schedule -------------------------------------------------------------------

resource "google_service_account" "scheduler_invoker" {
  account_id   = "scheduler-invoker"
  display_name = "Starts the pipeline job (Cloud Scheduler)"
}

# Start this one job, with arguments (daily or intraday); nothing else.
resource "google_cloud_run_v2_job_iam_member" "scheduler_runs_pipeline" {
  name     = google_cloud_run_v2_job.pipeline.name
  location = google_cloud_run_v2_job.pipeline.location
  role     = "roles/run.jobsExecutorWithOverrides"
  member   = "serviceAccount:${google_service_account.scheduler_invoker.email}"
}

resource "google_cloud_scheduler_job" "pipeline" {
  for_each = {
    # Every morning: the daily indexes of the past week.
    daily = "0 6 * * *"
    # Every 2 hours, 08:00-22:00: the latest-filings feed. The job does work
    # only on weekdays in filing season, and the steady successful runs keep
    # the "no successful run" alert quiet when all is well.
    intraday = "0 8-22/2 * * *"
  }

  name             = "pipeline-${each.key}"
  region           = var.region
  schedule         = each.value
  time_zone        = "America/New_York"
  attempt_deadline = "60s"

  retry_config {
    retry_count = 1
  }

  http_target {
    http_method = "POST"
    uri         = "https://run.googleapis.com/v2/projects/${var.project_id}/locations/${var.region}/jobs/${google_cloud_run_v2_job.pipeline.name}:run"
    headers     = { "Content-Type" = "application/json" }
    body = base64encode(jsonencode({
      overrides = { containerOverrides = [{ args = ["cloud-run", "--mode", each.key] }] }
    }))

    oauth_token {
      service_account_email = google_service_account.scheduler_invoker.email
      scope                 = "https://www.googleapis.com/auth/cloud-platform"
    }
  }

  depends_on = [google_cloud_run_v2_job_iam_member.scheduler_runs_pipeline]
}

# -- deploys --------------------------------------------------------------------

# Identity the deploy workflow uses: push pipeline images and point the job at
# a new one, nothing else.
resource "google_service_account" "pipeline_deployer" {
  account_id   = "pipeline-deployer"
  display_name = "Pipeline deployer (GitHub Actions)"
}

resource "google_artifact_registry_repository_iam_member" "pipeline_deployer_push" {
  repository = google_artifact_registry_repository.pipeline.name
  location   = google_artifact_registry_repository.pipeline.location
  role       = "roles/artifactregistry.writer"
  member     = "serviceAccount:${google_service_account.pipeline_deployer.email}"
}

resource "google_cloud_run_v2_job_iam_member" "pipeline_deployer_update" {
  name     = google_cloud_run_v2_job.pipeline.name
  location = google_cloud_run_v2_job.pipeline.location
  role     = "roles/run.developer"
  member   = "serviceAccount:${google_service_account.pipeline_deployer.email}"
}

resource "google_service_account_iam_member" "pipeline_deployer_acts_as_runtime" {
  service_account_id = google_service_account.pipeline_runtime.name
  role               = "roles/iam.serviceAccountUser"
  member             = "serviceAccount:${google_service_account.pipeline_deployer.email}"
}

resource "google_service_account_iam_member" "pipeline_deployer_wif" {
  service_account_id = google_service_account.pipeline_deployer.name
  role               = "roles/iam.workloadIdentityUser"
  member             = "principalSet://iam.googleapis.com/${local.wif_pool}/attribute.ref/refs/heads/main"
}

# -- alerts ---------------------------------------------------------------------
# Sent to an email channel the owner creates by hand (its ID is the repo
# variable GCP_ALERT_CHANNEL), so no email address is in the repo, the state
# or the public Actions logs. Without a channel, no alert policies are made.

resource "google_monitoring_alert_policy" "pipeline_failed" {
  count        = var.alert_channel == "" ? 0 : 1
  display_name = "Capital Radar: pipeline run failed"
  combiner     = "OR"

  # Any failed execution: an error, a crash, a timeout or running out of memory.
  conditions {
    display_name = "Pipeline job execution failed"
    condition_threshold {
      filter          = "${local.job_filter} AND metric.type=\"run.googleapis.com/job/completed_task_attempt_count\" AND metric.labels.result=\"failed\""
      comparison      = "COMPARISON_GT"
      threshold_value = 0
      duration        = "0s"
      aggregations {
        alignment_period   = "300s"
        per_series_aligner = "ALIGN_SUM"
      }
    }
  }

  notification_channels = [var.alert_channel]
  documentation {
    content   = "A pipeline run failed. The site keeps serving the last good data. See the job's logs in Cloud Run and the Data Pipeline page."
    mime_type = "text/markdown"
  }
}

resource "google_monitoring_alert_policy" "pipeline_error_logged" {
  count        = var.alert_channel == "" ? 0 : 1
  display_name = "Capital Radar: pipeline logged an error"
  combiner     = "OR"

  conditions {
    display_name = "ERROR in the pipeline job's logs"
    condition_matched_log {
      filter = "${local.job_filter} AND severity>=ERROR"
    }
  }

  alert_strategy {
    notification_rate_limit {
      period = "3600s"
    }
    auto_close = "86400s"
  }

  notification_channels = [var.alert_channel]
  documentation {
    content   = "The pipeline job logged an error. The site keeps serving the last good data."
    mime_type = "text/markdown"
  }
}

resource "google_monitoring_alert_policy" "pipeline_silent" {
  count        = var.alert_channel == "" ? 0 : 1
  display_name = "Capital Radar: no successful pipeline run in 12 hours"
  combiner     = "OR"

  # Runs succeed every 2 hours from 08:00 to 22:00 and at 06:00 (New York),
  # so 12 hours without one means the schedule or the job is broken.
  conditions {
    display_name = "No successful pipeline execution"
    condition_absent {
      filter   = "${local.job_filter} AND metric.type=\"run.googleapis.com/job/completed_task_attempt_count\" AND metric.labels.result=\"succeeded\""
      duration = "43200s"
      aggregations {
        alignment_period   = "3600s"
        per_series_aligner = "ALIGN_SUM"
      }
    }
  }

  notification_channels = [var.alert_channel]
  documentation {
    content   = "The pipeline has not completed a run in 12 hours. Check Cloud Scheduler and the job's logs."
    mime_type = "text/markdown"
  }
}
