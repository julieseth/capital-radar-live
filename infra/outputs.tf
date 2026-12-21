output "web_service_url" {
  description = "The service's run.app URL (works before DNS is set up)."
  value       = google_cloud_run_v2_service.web.uri
}

output "web_image_repository" {
  description = "Where the deploy workflow pushes website images."
  value       = local.web_image_repo
}

output "web_deployer_email" {
  description = "Service account for the deploy workflow (repo variable GCP_WEB_DEPLOY_SA)."
  value       = google_service_account.web_deployer.email
}

output "data_bucket" {
  description = "The pipeline's data bucket: its state, and the releases the website reads."
  value       = google_storage_bucket.data.name
}

output "pipeline_image_repository" {
  description = "Where the deploy workflow pushes pipeline images."
  value       = local.pipeline_image_repo
}

output "pipeline_deployer_email" {
  description = "Service account for the pipeline deploy workflow (repo variable GCP_PIPELINE_DEPLOY_SA)."
  value       = google_service_account.pipeline_deployer.email
}
