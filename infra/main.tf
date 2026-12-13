provider "google" {
  project = var.project_id
  region  = var.region
}

# Phase 2: web.tf (Artifact Registry, the Cloud Run website, its service
# accounts and domain mappings). Phase 3 adds the pipeline job, scheduler, data
# bucket, secrets and alerting.
