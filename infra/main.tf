provider "google" {
  project = var.project_id
  region  = var.region
}

# No resources yet. Phase 2 adds Artifact Registry and the Cloud Run web service;
# Phase 3 adds the pipeline job, scheduler, data bucket, secrets and alerting.
