variable "project_id" {
  description = "GCP project ID created by bootstrap/bootstrap.sh."
  type        = string
}

variable "region" {
  description = "Default region for regional resources."
  type        = string
  default     = "us-east1"
}
