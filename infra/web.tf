# Phase 2: the website on Cloud Run, its image repository, and the service
# accounts that run and deploy it. (The domain mappings are made by hand; see
# the note at the end of this file.)
#
# Terraform owns the service's configuration; the deploy workflow
# (.github/workflows/deploy-web.yml) owns which image runs. The first apply
# starts Google's sample image as a placeholder until the first deploy.

locals {
  # projects/<number>/locations/global/workloadIdentityPools/<pool>/providers/<provider>
  wif_parts      = split("/", var.wif_provider)
  project_number = local.wif_parts[1]
  wif_pool       = join("/", slice(local.wif_parts, 0, 6))
  web_image_repo = "${var.region}-docker.pkg.dev/${var.project_id}/${google_artifact_registry_repository.web.repository_id}"
}

resource "google_artifact_registry_repository" "web" {
  repository_id = "web"
  location      = var.region
  format        = "DOCKER"
  description   = "Capital Radar Live website images"

  # Keep the 3 newest images (for rollback); delete older ones after a day.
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

# Identity the website runs as. Its only access is reading the data bucket
# (pipeline.tf).
resource "google_service_account" "web_runtime" {
  account_id   = "web-runtime"
  display_name = "Website runtime (Cloud Run)"
}

# Identity the deploy workflow uses: push images to one repository and roll
# out one service, nothing else.
resource "google_service_account" "web_deployer" {
  account_id   = "web-deployer"
  display_name = "Website deployer (GitHub Actions)"
}

resource "google_cloud_run_v2_service" "web" {
  name     = "web"
  location = var.region
  ingress  = "INGRESS_TRAFFIC_ALL"

  template {
    service_account                  = google_service_account.web_runtime.email
    max_instance_request_concurrency = 80
    timeout                          = "30s"

    scaling {
      min_instance_count = 0 # scale to zero
      max_instance_count = 2
    }

    containers {
      image = "us-docker.pkg.dev/cloudrun/container/hello"

      ports {
        container_port = 8080
      }
      dynamic "env" {
        # Read releases from the pipeline's bucket; without it, the snapshot in the image.
        for_each = var.web_reads_bucket ? ["gs://${google_storage_bucket.data.name}"] : []
        content {
          name  = "DATA_BUCKET"
          value = env.value
        }
      }
      resources {
        limits = {
          cpu    = "1"
          memory = "512Mi"
        }
        cpu_idle          = true # CPU only while handling requests
        startup_cpu_boost = true
      }
      startup_probe {
        tcp_socket {
          port = 8080
        }
      }
    }
  }

  lifecycle {
    # The deploy workflow sets the image (and gcloud sets these client fields).
    ignore_changes = [
      template[0].containers[0].image,
      client,
      client_version,
    ]
  }
}

# The website is public.
resource "google_cloud_run_v2_service_iam_member" "web_public" {
  name     = google_cloud_run_v2_service.web.name
  location = google_cloud_run_v2_service.web.location
  role     = "roles/run.invoker"
  member   = "allUsers"
}

resource "google_artifact_registry_repository_iam_member" "web_deployer_push" {
  repository = google_artifact_registry_repository.web.name
  location   = google_artifact_registry_repository.web.location
  role       = "roles/artifactregistry.writer"
  member     = "serviceAccount:${google_service_account.web_deployer.email}"
}

resource "google_cloud_run_v2_service_iam_member" "web_deployer_deploy" {
  name     = google_cloud_run_v2_service.web.name
  location = google_cloud_run_v2_service.web.location
  role     = "roles/run.developer"
  member   = "serviceAccount:${google_service_account.web_deployer.email}"
}

# Deploying a revision that runs as web-runtime requires acting as it.
resource "google_service_account_iam_member" "web_deployer_acts_as_runtime" {
  service_account_id = google_service_account.web_runtime.name
  role               = "roles/iam.serviceAccountUser"
  member             = "serviceAccount:${google_service_account.web_deployer.email}"
}

# Only workflow runs on main may use the deployer: the provider already limits
# tokens to this repository, and pull requests carry a refs/pull/... ref.
resource "google_service_account_iam_member" "web_deployer_wif" {
  service_account_id = google_service_account.web_deployer.name
  role               = "roles/iam.workloadIdentityUser"
  member             = "principalSet://iam.googleapis.com/${local.wif_pool}/attribute.ref/refs/heads/main"
}

# Domain mappings for capitalradarlive.com and www are not in Terraform: Cloud
# Run only lets an identity that is a verified owner of the domain in Search
# Console create them, and Search Console does not accept a service account as
# an owner. The owner creates them once with gcloud (see infra/bootstrap/README.md).
