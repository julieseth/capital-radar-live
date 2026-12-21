variable "project_id" {
  description = "GCP project ID created by bootstrap/bootstrap.sh."
  type        = string
}

variable "region" {
  description = "Default region for regional resources."
  type        = string
  default     = "us-east1"
}

variable "wif_provider" {
  description = "Full name of the GitHub Actions workload identity provider (repo variable GCP_WIF_PROVIDER)."
  type        = string

  validation {
    condition     = can(regex("^projects/[0-9]+/locations/global/workloadIdentityPools/[^/]+/providers/[^/]+$", var.wif_provider))
    error_message = "wif_provider must look like projects/<number>/locations/global/workloadIdentityPools/<pool>/providers/<provider>."
  }
}

variable "alert_channel" {
  description = "Monitoring notification channel for pipeline alerts (repo variable GCP_ALERT_CHANNEL), created by hand. Empty: no alert policies."
  type        = string
  default     = ""

  validation {
    condition     = var.alert_channel == "" || can(regex("^projects/[^/]+/notificationChannels/[0-9]+$", var.alert_channel))
    error_message = "alert_channel must look like projects/<project>/notificationChannels/<number>."
  }
}

variable "web_reads_bucket" {
  description = "Serve the website from the pipeline's data bucket instead of the snapshot baked into its image. Turn on after the first pipeline run has published."
  type        = bool
  default     = false
}
