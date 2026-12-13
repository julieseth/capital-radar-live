terraform {
  required_version = ">= 1.9"

  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 8.12"
    }
  }

  # Bucket and prefix are passed at init time:
  #   terraform init -backend-config="bucket=$TF_STATE_BUCKET" -backend-config="prefix=capital-radar-live"
  # The bucket is created by bootstrap/bootstrap.sh, not by Terraform.
  backend "gcs" {}
}
