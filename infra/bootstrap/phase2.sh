#!/usr/bin/env bash
# Phase 2 setup for Capital Radar Live. Run it yourself in Cloud Shell, once,
# before the Phase 2 pull request's Terraform plan:
#
#   PROJECT_ID=capital-radar-live-xxxx bash phase2.sh
#
# Turns on the Cloud Run and Artifact Registry APIs (free by themselves) and
# gives terraform-deployer the roles Terraform needs to create the website:
#   roles/run.admin                 Cloud Run service, its IAM, domain mappings
#   roles/artifactregistry.admin    the image repository and its IAM
#   roles/iam.serviceAccountAdmin   web-runtime and web-deployer, and their IAM
#   roles/iam.serviceAccountUser    run the service as web-runtime
# Safe to rerun.
set -euo pipefail

: "${PROJECT_ID:?set PROJECT_ID, e.g. capital-radar-live-xxxx}"
SA_EMAIL="terraform-deployer@${PROJECT_ID}.iam.gserviceaccount.com"

run() { printf '+ %s\n' "$*" >&2; "$@"; }

echo "== 1. APIs"
run gcloud services enable --project="$PROJECT_ID" \
  run.googleapis.com \
  artifactregistry.googleapis.com

echo "== 2. Roles for terraform-deployer"
for role in roles/run.admin roles/artifactregistry.admin \
            roles/iam.serviceAccountAdmin roles/iam.serviceAccountUser; do
  run gcloud projects add-iam-policy-binding "$PROJECT_ID" \
    --member="serviceAccount:${SA_EMAIL}" --role="$role" --condition=None >/dev/null
done

echo
echo "== 3. Next, by hand: verify capitalradarlive.com for Cloud Run domain mapping"
cat <<TXT
  a. Run: gcloud domains verify capitalradarlive.com
     It opens Google Search Console. Add the TXT record it shows at GoDaddy
     (Domain > DNS > Add new record: type TXT, name @), then click Verify.
  b. Make terraform-deployer a verified owner too, so Terraform can map the
     domain: in Search Console open Settings > Users and permissions, use the
     menu next to your own entry > "Manage property owners", then "Add an owner":
       ${SA_EMAIL}
TXT
