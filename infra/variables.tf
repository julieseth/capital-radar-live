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

variable "domain" {
  description = "The site's domain."
  type        = string
  default     = "capitalradarlive.com"
}

variable "map_domain" {
  description = "Map the domain and www to the service. Needs the domain verified in Search Console, with terraform-deployer as an owner."
  type        = bool
  default     = true
}
