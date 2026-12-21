#!/usr/bin/env bash
# Phase 3 setup for Capital Radar Live. Run it yourself in Cloud Shell, once,
# before the Phase 3 pull request's Terraform plan:
#
#   PROJECT_ID=capital-radar-live-xxxx bash phase3.sh
#
# 1. Turns on the Cloud Scheduler, Secret Manager and Cloud Monitoring APIs
#    (free by themselves).
# 2. Gives terraform-deployer the roles Terraform needs for the pipeline:
#      roles/storage.admin                  the data bucket and its IAM
#      roles/secretmanager.admin            reading the two secrets' names, and
#                                           letting the job read their values
#      roles/cloudscheduler.admin           the two schedules
#      roles/monitoring.alertPolicyEditor   the alert policies
# 3. Creates the two secrets the pipeline job reads, and asks you for their
#    values (typed input is not shown or logged):
#      sec-user-agent     "Capital Radar Live <contact email>", sent to SEC
#      openfigi-api-key   your OpenFIGI API key, or "none" to go without one
#    A secret that already has a value is left alone, so rerunning is safe.
#    To change a value later:
#      printf '%s' 'NEW VALUE' | gcloud secrets versions add NAME --data-file=-
#
# Nothing here is billable at this project's size: 2 secrets with one version
# each are within Secret Manager's free tier.
set -euo pipefail

: "${PROJECT_ID:?set PROJECT_ID, e.g. capital-radar-live-xxxx}"
SA_EMAIL="terraform-deployer@${PROJECT_ID}.iam.gserviceaccount.com"

run() { printf '+ %s\n' "$*" >&2; "$@"; }

echo "== 1. APIs"
run gcloud services enable --project="$PROJECT_ID" \
  cloudscheduler.googleapis.com \
  secretmanager.googleapis.com \
  monitoring.googleapis.com

echo "== 2. Roles for terraform-deployer"
for role in roles/storage.admin roles/secretmanager.admin \
            roles/cloudscheduler.admin roles/monitoring.alertPolicyEditor; do
  run gcloud projects add-iam-policy-binding "$PROJECT_ID" \
    --member="serviceAccount:${SA_EMAIL}" --role="$role" --condition=None >/dev/null
done

echo "== 3. Secrets for the pipeline job"
secret() {
  local name="$1" prompt="$2" value
  if ! gcloud secrets describe "$name" --project="$PROJECT_ID" >/dev/null 2>&1; then
    run gcloud secrets create "$name" --project="$PROJECT_ID" --replication-policy=automatic
  fi
  if gcloud secrets versions list "$name" --project="$PROJECT_ID" \
      --filter="state=ENABLED" --format="value(name)" --limit=1 | grep -q .; then
    echo "   $name already has a value; left as it is."
    return
  fi
  read -rsp "   $prompt: " value
  echo
  if [ -z "$value" ]; then
    echo "   empty value; run this script again to set $name." >&2
    exit 1
  fi
  printf '%s' "$value" | run gcloud secrets versions add "$name" \
    --project="$PROJECT_ID" --data-file=- >/dev/null
}
secret sec-user-agent "SEC user agent, e.g. 'Capital Radar Live you@example.com'"
secret openfigi-api-key "OpenFIGI API key (or type none)"

echo
echo "== 4. Next, by hand: an email channel for alerts"
echo "   gcloud beta monitoring channels create --project=$PROJECT_ID \\"
echo "     --type=email --display-name='Capital Radar alerts' \\"
echo "     --channel-labels=email_address=YOUR_EMAIL"
echo "   Then send the channel name it prints (projects/.../notificationChannels/NUMBER)"
echo "   to be set as the repository variable GCP_ALERT_CHANNEL."
