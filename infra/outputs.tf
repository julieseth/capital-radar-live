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
