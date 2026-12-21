# Phase 3 plan: the pipeline in the cloud, with daily updates

Status: approved by the owner on 2026-12-21.

## Changes made while building (and why)

- **Secrets are created by `phase3.sh`, not by Terraform.** Cloud Run can refuse to create a job that references a secret with no value yet. So the script creates both secrets in Cloud Shell and asks for their values before the apply; Terraform only grants the job access. The values never pass through Terraform or its state. The OpenFIGI secret accepts `none` when there is no key.
- **The 2-hourly schedule fires every day; the job decides whether to work.** Cloud Monitoring's "missing data" alerts can wait at most 23.5 hours, so "no successful run in 30 hours" isn't possible. Every run succeeds quickly when there is nothing to do (outside filing season, or on weekends, without contacting SEC), so a healthy system records a success at least every 8 hours, and the alert waits 12.
- **Failure alerts use the job's task metric** (`completed_task_attempt_count`, result `failed`) for crashes, timeouts and running out of memory, plus the log-based ERROR alert the spec asks for.
- **No bucket lifecycle rule for old releases.** A time-based rule could delete the live manifest after a quiet month. The job deletes old releases and unused objects itself every Sunday instead, keeping the newest 10 and always the live one.
- **The pipeline CI check** builds the image and runs `cloud-run --help` plus an import check that loads the watchlist (55 institutions) and the Cloud Storage client. The run against the fake EDGAR and bucket is covered by the unit tests (`tests/test_cloud.py`) rather than inside the container.

## Context

The site is live, but its data is a snapshot taken on Dec 13 and baked into the website image. Nothing updates it. Phase 3 (spec, "Phase 3") moves the pipeline into Google Cloud:

- **Schedule.** A scheduled job checks EDGAR every morning, and every 2 hours on weekdays in filing season.
- **Data handling.** It processes only new filings from the 55 watchlist institutions and publishes the JSON to Cloud Storage.
- **Website.** The site reads from that bucket.
- **Safety.** A failed run keeps the last good data on the site and sends an alert.

**Done when** (from the spec):
- three scheduled runs in a row succeed
- rerunning the same day changes nothing
- a forced failure sends an alert

**Timing.** Q4 2026 filings start arriving in early January. The next filing season runs from about Jan 24 to the Feb 14 deadline. This should be live before then.

## What I found that shapes the plan

- **A full run is too slow and too costly to repeat every 2 hours.** Today `capital-radar run` takes about 11 minutes and makes about 600 SEC requests, even when nothing is new.
  - The cloud job needs a fast path. It reads the EDGAR daily index (checked: 92 KB, which listed 14 13F-HRs on Dec 18) or the latest-filings feed (checked: Atom XML, 100 entries per page). Then it fetches only filings from watchlist CIKs that aren't already in the database.
  - When there are none, it exits in seconds.
- **New filings for the current quarter wouldn't show until the deadline.** `latest_reported_quarter` (`pipeline/src/capital_radar/quarters.py`) only includes a quarter after its 45-day deadline has passed.
  - So Q4 2026 filings from January would stay hidden until Feb 15, which breaks the spec's "each filing appears on the site within hours".
- **The exports are 22,891 files (193 MB).** Only `meta.json` changes between identical runs, because exports are deterministic (`export.py` docstring).
  - Re-uploading everything after each new filing would be slow, and would cost about $0.10 in storage write operations each time.
  - A failed upload part-way through would leave the site with a mix of old and new files.
- **Cloud Run's temporary disk counts against memory.** The job's working files are the SQLite database (82 MB), the exports (193 MB) and, on a first full run, about 670 MB of SEC downloads. All of them have to fit in the job's memory limit.

## How it will work

### 1. The pipeline job (`pipeline/`)

- **New command `capital-radar cloud-run --mode daily|intraday`.**
  1. Takes a lock in the bucket.
  2. Downloads the SQLite state from the bucket. If there is no state yet, it starts a full first run.
  3. Finds new filings:
     - `daily` mode reads the EDGAR daily index for the last 7 days, or back to the last successful daily run if that's longer.
     - `intraday` mode reads the latest-filings feed for 13F-HR, paging back to the previous check.
     - Either way it keeps only watchlist CIKs whose accession isn't in the database yet.
  4. If nothing is new, it only updates the run status and exits.
  5. If something is new, it fetches the submissions for just those institutions. It then reuses the existing steps from `pipeline.py`: `fetch_filings`, `build_holdings`, `map_tickers`, `map_sectors` and `compute_changes`.
  6. Exports, checks, publishes (section 2), then uploads the new database with a precondition, so a parallel run can never overwrite it.
- **Filing-season check in code.** The 2-hourly schedule runs on every weekday all year. Outside the three weeks before Feb 14, May 15, Aug 14 and Nov 14, the job exits at once without contacting SEC.
  - This needs 2 scheduler jobs, which are free, instead of 9 date-window schedules (about $0.60/month).
  - Unlike a cron line, the code can be unit-tested.
- **In-progress quarter.** Once a quarter has ended, its filings are fetched and exported straight away. It appears in the period picker as "Q4 2026 · in progress, 12 of 55 filed".
  - The dashboard's default stays the latest complete quarter until the deadline passes.
  - Institution pages and the latest-filings list show new filings within hours.
- **SEC rules stay as they are.** The run still sends the User-Agent, stays at 8 requests/s or less, and caches on its temporary disk during the run.
  - The latest-filings feed and today's daily index are never cached, because otherwise new filings would be missed.
  - Filing documents aren't needed again after a run, because their parsed rows are stored in SQLite.
- **Container.** `pipeline/Dockerfile`: Python 3.12 slim, pinned by digest, installed with uv from `uv.lock`, run as a non-root user.
- **Settings.** The job reads `SEC_USER_AGENT` and `OPENFIGI_API_KEY` from Secret Manager, and `DATA_BUCKET` from its environment.

### 2. Publishing without breaking the site

The bucket layout:
- `objects/<sha256>.json` holds the file contents, each stored once.
- `releases/<id>.json` is a manifest mapping each export path to its object.
- `current.json` names the live release and holds the run status: last check time, last 30 runs and their results.

A publish:
1. Uploads only objects that don't exist yet. A new filing typically changes a few hundred to a few thousand files, not 23,000.
2. Writes the manifest.
3. Switches `current.json` last.

This keeps the site consistent:
- Until step 3, the site keeps serving the previous release. A run that fails part-way leaves it untouched, which is the spec's "last good data".
- A rerun with no new filings produces identical objects and only refreshes the run status, so the data doesn't change.
- Before uploading, the job runs the existing `snapshot.py` checks on every file: allowed paths only, valid JSON, no email address and no `SEC_USER_AGENT` value.
- Once a week, the job deletes objects that none of the last 10 releases use.

### 3. Website (`web/`)

- **Bucket reads.** `web/src/lib/data.ts` gets a second data source: it reads `current.json` and the manifest from the bucket.
  - It uses Cloud Storage's JSON API with `fetch` and a token from the Cloud Run metadata server, so no new npm dependency.
  - It checks `current.json` at most once a minute.
  - Objects never change, so the size-capped LRU cache keys them by hash and needs no clearing.
  - Local development, the tests and CI keep reading a plain folder (`DATA_DIR`).
- **Status line** changes from "Snapshot · data as of …" to "Live · checked 2 h ago · data as of …".
- **In-progress quarter** gets its label, and an "N of 55 filed" note on the dashboard and filings pages.
- **Data Pipeline page** (currently "Soon" in the sidebar): shows the last 30 runs (time, type, new filings, result) and the schedule. This is also how anyone, including me, can check the "three runs in a row" item without Cloud access.
- **After cutover,** the image no longer contains the data snapshot. `deploy-web.yml` stops downloading the release, and `web/snapshot.json` is retired.

### 4. Infrastructure (`infra/pipeline.tf`, plus small changes to `web.tf`)

- **Bucket `<project>-data`** in us-east1: uniform access, private, no public access, object versioning off.
  - Lifecycle rules delete old release manifests after 30 days, except the newest.
- **Service account `pipeline-runtime`:** read/write on that bucket only, and access to the 2 pipeline secrets only.
- **Service account `web-runtime`** (already exists): gains read-only access to that bucket.
- **Secret Manager:** `sec-user-agent` and `openfigi-api-key` are created empty. You add the values, so they never appear in Terraform state or logs.
- **Artifact Registry repository `pipeline`:** keeps the 3 newest images.
- **Cloud Run Job `pipeline`:** 1 vCPU, 2 GiB, 1-hour timeout, no automatic retries (the alert fires instead).
  - Terraform leaves its image alone, the same pattern as the website.
- **Cloud Scheduler** (America/New_York), using its own `scheduler-invoker` service account allowed to start only this job:
  - daily at 06:00 with `--mode daily`
  - weekdays every 2 hours from 08:00 to 22:00 with `--mode intraday`
- **Alerts** go to an email notification channel that you create; Terraform only receives its ID:
  - a log-based alert when a run logs a failure or the job execution fails (crash, timeout, out of memory)
  - an alert when there has been no successful run for 30 hours
- **Service account `pipeline-deployer`:** can push to the `pipeline` repository and update the job's image only, and can be used only from `main` (same pattern as `web-deployer`).
- **New workflow `.github/workflows/deploy-pipeline.yml`:** runs on merges to `main` that touch `pipeline/`, plus a manual trigger. It builds and pushes the image and updates the job.
- **Website switch:** a new Terraform variable `web_reads_bucket`, default `false`. A one-line follow-up PR flips it after the first cloud run has published, so the site is never pointed at an empty bucket.

### 5. Tests and CI

- **New fixtures** from real EDGAR responses (not invented): a daily index and a latest-filings feed page.
- **Unit tests:**
  - parsing both sources and filtering to watchlist CIKs
  - season windows, including the Feb 14 boundary and weekends
  - in-progress quarter selection
  - a fast path that exits without publishing
  - a rerun that makes no writes
  - a failure part-way that leaves `current.json` unchanged
  - the lock and a parallel-run conflict
  - publish uploading only changed objects
- **Fake bucket.** The bucket is behind a small interface, so tests use a local folder.
- **Website tests:** read through a manifest from a local folder in the bucket layout; the existing golden page tests stay as they are.
- **CI:** adds a pipeline container build and run (`--help` and a run against the fixtures with the fake bucket) next to the web container check.
- **Docs:** README, `pipeline/README.md`, `CLAUDE.md` and Methodology are updated: how updates work, the in-progress quarter, and the alerts.

## Steps that cost money or need you (each command shown before it runs)

**A. Cloud Shell setup (`infra/bootstrap/phase3.sh`), before merging.**
- Turns on the Cloud Scheduler, Secret Manager and Cloud Monitoring APIs.
- Gives `terraform-deployer` four roles:
  - `roles/storage.admin`
  - `roles/secretmanager.admin`
  - `roles/cloudscheduler.admin`
  - `roles/monitoring.alertPolicyEditor`
- Creates nothing billable. I'll double-check the exact role list against the Terraform plan, so we don't repeat run #8.

**B. Alert email (Cloud Shell, by you).**
- Run: `gcloud beta monitoring channels create --type=email --display-name="Capital Radar alerts" --channel-labels=email_address=<your email>`
- Then give me the channel ID it prints. With your approval, I'll set it as the repo variable `GCP_ALERT_CHANNEL`. Your email address stays out of the repo, Terraform state and the public Actions logs.

**C. OpenFIGI API key (optional, recommended).** It's free at openfigi.com and makes ticker lookups much faster. You add it in step E.

**D. Merge, then approve `terraform apply` (billable).** It creates the bucket, the 3 service accounts, the 2 empty secrets, the job, the 2 schedules, the alerts and the repository.

**E. Secret values (Cloud Shell, by you), after D.**
- `printf '%s' 'Capital Radar Live <contact email>' | gcloud secrets versions add sec-user-agent --data-file=-`
- If you got the OpenFIGI key: `printf '%s' '<key>' | gcloud secrets versions add openfigi-api-key --data-file=-`

**F. Deployer variable and first image (small storage cost).**
- With your approval: `gh variable set GCP_PIPELINE_DEPLOY_SA`
- Then a manual run of `deploy-pipeline.yml`.

**G. First full cloud run (Cloud Shell, by you):** `gcloud run jobs execute pipeline --region=us-east1 --args=cloud-run,--mode,daily --wait`
- It starts from an empty bucket, so it does the full 5-quarter download, about 15–30 minutes.
- Then I open the follow-up PR that switches the website to the bucket. Merging it means one more apply approval and a website deploy.

**H. Forced-failure test (Cloud Shell, by you):** `gcloud run jobs execute pipeline --region=us-east1 --args=cloud-run,--mode,daily,--fail-for-alert-test --wait`
- The alert email should arrive within a few minutes, and the site must stay unchanged.

**Expected cost:** well under $1/month, mostly within the free tiers. The job runs for seconds on most days. 2 scheduler jobs are free (3 per billing account). The bucket holds a few hundred MB in us-east1, which is within the 5 GB free tier. Secrets and alerts are within their free allowances. The $10 budget alert stays.

## Verification ("Done when")

- **Three scheduled runs in a row succeed:** checked on the Data Pipeline page and in `current.json`. You can also confirm with `gcloud run jobs executions list --job=pipeline --region=us-east1`.
- **A rerun of the same day changes nothing:** run step G's command twice. The second run reports 0 new filings, and the `current.json` release ID doesn't change. A unit test covers the same case.
- **A forced failure sends an alert:** step H. You confirm the email, and I confirm the site still shows the previous release.
- **Every time:** CI green; then, after cutover, every page loads on capitalradarlive.com with "Live · checked …".

## Branch and PRs

- `phase-3-pipeline-cloud`: one PR with everything above (website still on the snapshot).
- A one-line follow-up PR that sets `web_reads_bucket = true`, opened after step G.
