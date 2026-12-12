#!/usr/bin/env bash
# One-time bootstrap for Capital Radar Live. Run it yourself in Cloud Shell,
# signed in as a user who can create projects and administer the billing account.
#
#   PROJECT_ID=capital-radar-live-xxxx BILLING_ACCOUNT=XXXXXX-XXXXXX-XXXXXX bash bootstrap.sh
#
# Creates: the project, the billing link, a $10/month budget, the Terraform state
# bucket, Workload Identity Federation for GitHub Actions, and the terraform-deployer
# service account. Every step checks for existing resources, so it is safe to rerun.
set -euo pipefail

: "${PROJECT_ID:?set PROJECT_ID, e.g. capital-radar-live-xxxx}"
: "${BILLING_ACCOUNT:?set BILLING_ACCOUNT (gcloud billing accounts list)}"
REGION="${REGION:-us-east1}"
GITHUB_REPO="${GITHUB_REPO:-julieseth/capital-radar-live}"
# Numeric repository ID (gh api repos/julieseth/capital-radar-live --jq .id).
# Pinning the ID rather than the name stops a re-created repo with the same name from
# inheriting access.
GITHUB_REPO_ID="${GITHUB_REPO_ID:-1494239408}"

BUCKET="${PROJECT_ID}-tfstate"
POOL="github"
PROVIDER="github-actions"
SA_NAME="terraform-deployer"
SA_EMAIL="${SA_NAME}@${PROJECT_ID}.iam.gserviceaccount.com"
BUDGET_NAME="capital-radar-live monthly"

run() { printf '+ %s\n' "$*" >&2; "$@"; }

echo "== 1. Project and billing"
if gcloud projects describe "$PROJECT_ID" >/dev/null 2>&1; then
  echo "project $PROJECT_ID exists"
else
  run gcloud projects create "$PROJECT_ID" --name="Capital Radar Live"
fi
run gcloud billing projects link "$PROJECT_ID" --billing-account="$BILLING_ACCOUNT"
PROJECT_NUMBER="$(gcloud projects describe "$PROJECT_ID" --format='value(projectNumber)')"

echo "== 2. APIs"
run gcloud services enable --project="$PROJECT_ID" \
  serviceusage.googleapis.com \
  cloudresourcemanager.googleapis.com \
  iam.googleapis.com \
  iamcredentials.googleapis.com \
  sts.googleapis.com \
  storage.googleapis.com \
  billingbudgets.googleapis.com

echo "== 3. Budget alert (\$10/month)"
if gcloud billing budgets list --billing-account="$BILLING_ACCOUNT" \
     --billing-project="$PROJECT_ID" --format='value(displayName)' | grep -qxF "$BUDGET_NAME"; then
  echo "budget '$BUDGET_NAME' exists"
else
  run gcloud billing budgets create \
    --billing-account="$BILLING_ACCOUNT" \
    --billing-project="$PROJECT_ID" \
    --display-name="$BUDGET_NAME" \
    --budget-amount=10USD \
    --filter-projects="projects/$PROJECT_ID" \
    --threshold-rule=percent=0.5 \
    --threshold-rule=percent=0.9 \
    --threshold-rule=percent=1.0 \
    --threshold-rule=percent=1.0,basis=forecasted-spend
fi

echo "== 4. Terraform state bucket"
if gcloud storage buckets describe "gs://$BUCKET" >/dev/null 2>&1; then
  echo "bucket gs://$BUCKET exists"
else
  run gcloud storage buckets create "gs://$BUCKET" \
    --project="$PROJECT_ID" \
    --location="$REGION" \
    --uniform-bucket-level-access \
    --public-access-prevention
fi
run gcloud storage buckets update "gs://$BUCKET" --versioning

echo "== 5. Workload Identity Federation"
if gcloud iam workload-identity-pools describe "$POOL" --project="$PROJECT_ID" \
     --location=global >/dev/null 2>&1; then
  echo "pool $POOL exists"
else
  run gcloud iam workload-identity-pools create "$POOL" \
    --project="$PROJECT_ID" --location=global --display-name="GitHub Actions"
fi
# Tokens are accepted only from this repository, and only for pushes to main
# (including the production environment) or pull requests. GitHub does not issue
# OIDC tokens to pull requests from forks.
CONDITION="assertion.repository_id=='${GITHUB_REPO_ID}' && (assertion.ref=='refs/heads/main' || assertion.event_name=='pull_request')"
MAPPING="google.subject=assertion.sub,attribute.repository_id=assertion.repository_id,attribute.repository=assertion.repository,attribute.ref=assertion.ref,attribute.event_name=assertion.event_name"
if gcloud iam workload-identity-pools providers describe "$PROVIDER" --project="$PROJECT_ID" \
     --location=global --workload-identity-pool="$POOL" >/dev/null 2>&1; then
  echo "provider $PROVIDER exists"
else
  run gcloud iam workload-identity-pools providers create-oidc "$PROVIDER" \
    --project="$PROJECT_ID" --location=global --workload-identity-pool="$POOL" \
    --display-name="GitHub Actions OIDC" \
    --issuer-uri="https://token.actions.githubusercontent.com" \
    --attribute-mapping="$MAPPING" \
    --attribute-condition="$CONDITION"
fi

echo "== 6. terraform-deployer service account"
if gcloud iam service-accounts describe "$SA_EMAIL" --project="$PROJECT_ID" >/dev/null 2>&1; then
  echo "service account $SA_EMAIL exists"
else
  run gcloud iam service-accounts create "$SA_NAME" \
    --project="$PROJECT_ID" --display-name="Terraform deployer (GitHub Actions)"
fi
# Least privilege for Phase 0: read/write Terraform state only. Later phases add
# roles as Terraform starts managing resources.
run gcloud storage buckets add-iam-policy-binding "gs://$BUCKET" \
  --member="serviceAccount:$SA_EMAIL" --role=roles/storage.objectAdmin >/dev/null
run gcloud iam service-accounts add-iam-policy-binding "$SA_EMAIL" \
  --project="$PROJECT_ID" \
  --role=roles/iam.workloadIdentityUser \
  --member="principalSet://iam.googleapis.com/projects/${PROJECT_NUMBER}/locations/global/workloadIdentityPools/${POOL}/attribute.repository_id/${GITHUB_REPO_ID}" >/dev/null

echo
echo "== 7. Done. Set these GitHub repository variables (not secrets):"
WIF_PROVIDER="projects/${PROJECT_NUMBER}/locations/global/workloadIdentityPools/${POOL}/providers/${PROVIDER}"
cat <<EOF
gh variable set GCP_PROJECT_ID   --repo $GITHUB_REPO --body "$PROJECT_ID"
gh variable set GCP_WIF_PROVIDER --repo $GITHUB_REPO --body "$WIF_PROVIDER"
gh variable set GCP_TF_SA        --repo $GITHUB_REPO --body "$SA_EMAIL"
gh variable set TF_STATE_BUCKET  --repo $GITHUB_REPO --body "$BUCKET"
EOF
