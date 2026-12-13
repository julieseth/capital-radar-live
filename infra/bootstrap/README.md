# Cloud bootstrap

`bootstrap.sh` creates the few resources Terraform itself depends on. You run it once, by hand, in [Cloud Shell](https://shell.cloud.google.com), signed in as a user who can create projects and manage the billing account. After that, every `terraform plan` and `apply` runs in GitHub Actions.

| Resource | Why it is not in Terraform |
| --- | --- |
| Project and billing link | Terraform needs a project to run in |
| $10/month budget alert | Needed before anything billable exists (Phase 0 "Done when") |
| `gs://<project>-tfstate` (versioned, private) | Holds the Terraform state |
| Workload Identity pool `github`, provider `github-actions` | Lets GitHub Actions authenticate without key files |
| Service account `terraform-deployer` | The identity Terraform runs as in CI |

This is the one deliberate exception to "Terraform for every GCP resource".

## Run it

```bash
gcloud billing accounts list            # find your billing account ID
PROJECT_ID=capital-radar-live-<suffix> \
BILLING_ACCOUNT=XXXXXX-XXXXXX-XXXXXX \
bash bootstrap.sh
```

Optional settings: `REGION` (default `us-east1`), `GITHUB_REPO` and `GITHUB_REPO_ID`. The script prints each command before running it and skips resources that already exist. At the end it prints the four `gh variable set` commands for the repo.

## Access rules

- The WIF provider accepts tokens only from the repository's numeric ID, and only for pushes to `main` or for pull requests. GitHub issues no OIDC tokens to pull requests from forks.
- `terraform-deployer` has `roles/storage.objectAdmin` on the state bucket. `phase2.sh` adds the four project roles listed above; later phases add more as Terraform takes on resources.
- No service account key files are created.

## Phase 2 additions

`phase2.sh` turns on the Cloud Run and Artifact Registry APIs and gives `terraform-deployer` the roles Terraform needs for the website (`run.admin`, `artifactregistry.admin`, `iam.serviceAccountAdmin`, `iam.serviceAccountUser`). Run it once in Cloud Shell:

```bash
PROJECT_ID=capital-radar-live-<suffix> bash phase2.sh
```

## Domain mappings (by hand, once)

Cloud Run lets only a verified owner of a domain map it, and Search Console does not accept a service account as an owner, so these two mappings are not in Terraform. Run these yourself in Cloud Shell, signed in as the account that verified the domain, after Terraform has created the `web` service:

```bash
PROJECT_ID=capital-radar-live-<suffix>
gcloud domains list-user-verified                 # capitalradarlive.com must be listed
gcloud beta run domain-mappings create --service=web --domain=capitalradarlive.com \
  --region=us-east1 --project="$PROJECT_ID"
gcloud beta run domain-mappings create --service=web --domain=www.capitalradarlive.com \
  --region=us-east1 --project="$PROJECT_ID"
# The DNS records to add at the registrar:
gcloud beta run domain-mappings describe --domain=capitalradarlive.com \
  --region=us-east1 --project="$PROJECT_ID" --format='yaml(status.resourceRecords)'
gcloud beta run domain-mappings describe --domain=www.capitalradarlive.com \
  --region=us-east1 --project="$PROJECT_ID" --format='yaml(status.resourceRecords)'
```

If `capitalradarlive.com` is not listed, run `gcloud domains verify capitalradarlive.com` first and add the TXT record it gives you. Google issues the HTTPS certificates once the DNS records resolve, usually within an hour; `describe` shows the progress under `status.conditions`. The website redirects `www` to the main domain itself.

## Check

```bash
gcloud billing budgets list --billing-account=$BILLING_ACCOUNT --billing-project=$PROJECT_ID
gcloud storage buckets describe gs://$PROJECT_ID-tfstate --format='value(versioning_enabled,public_access_prevention)'
```
