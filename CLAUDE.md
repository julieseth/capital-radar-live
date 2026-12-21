# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project status

Capital Radar Live (capitalradarlive.com) is a public site showing quarter-over-quarter stock buying and selling by ~45 sovereign wealth funds, public pensions, endowments and foundations, from their SEC 13F filings. **`docs/SPEC.md` is the source of truth. Read all of it before starting any work.** It defines seven phases (0–6), each deployable on its own.

Repo: `julieseth/capital-radar-live` (public). Phase 0 (foundations) is on branch `phase-0-foundations`. Mockup screenshots are in `docs/design/` (`dashboard.png`, `institution.png`).

## Commands

uv and terraform live in `~/.local/bin`. Python commands run from `pipeline/`:

```bash
uv sync                                   # create .venv with dev tools (uses uv.lock)
uv run ruff check                         # lint
uv run ruff format                        # format (CI runs --check)
uv run mypy                               # strict type-check of src/ and tests/
uv run pytest                             # all tests
uv run pytest tests/test_smoke.py::test_package_imports   # one test
uv run pytest --update-golden             # regenerate tests/golden after an intended export change
uv run capital-radar resolve [--write]    # watchlist names -> CIKs (review table; never guesses)
uv run capital-radar run --quarters 5     # fetch, diff, map tickers/sectors, export to DATA_DIR
uv run capital-radar snapshot --out X     # checked, reproducible exports.tar.gz for the website
DATA_BUCKET=/tmp/b uv run capital-radar cloud-run --mode daily   # one scheduled run; a folder stands in for the bucket
```

Website commands run from `web/` (Node 22.23+; Node 24 in CI and the image):

```bash
npm ci
npm run build && DATA_DIR=../pipeline/data/exports npm start   # http://localhost:4321
npm run check                             # astro check (strict TypeScript)
npm run format:check                      # prettier (it can drop spaces in <caption> text: keep captions as one {`...`} expression)
npm test                                  # vitest; page tests start dist/ on pipeline/tests/golden, so build first
```

`pipeline/watchlist.json` holds the 55 owner-confirmed institutions. Never add a CIK that `resolve` or the EDGAR index didn't produce, and get the owner's confirmation for any change to the list.

Terraform (local is for fmt/validate only; plan and apply run in GitHub Actions):

```bash
terraform -chdir=infra fmt -recursive
terraform -chdir=infra init -backend=false && terraform -chdir=infra validate
```

CI (`.github/workflows/ci.yml`) runs the jobs `python` (also builds and runs the pipeline image), `web` (audit, format, check, build, tests, Lighthouse accessibility ≥ 90, container build and run), `terraform` (fmt, validate, shellcheck) and `gitleaks` on every PR. `deploy-web.yml` builds and deploys the website on merges to `main` that touch `web/`, as `web-deployer` (repo variable `GCP_WEB_DEPLOY_SA`). `deploy-pipeline.yml` does the same for the pipeline job's image, as `pipeline-deployer` (`GCP_PIPELINE_DEPLOY_SA`). Alert emails go to a notification channel the owner made by hand (`GCP_ALERT_CHANNEL`); the job's secret values are set by the owner with `infra/bootstrap/phase3.sh`, never through Terraform. `terraform.yml` runs `plan` on PRs touching `infra/` and `apply` on `main` (in the `production` environment, limited to `main`, where every apply waits for `julieseth`'s approval), and authenticates through WIF with the repo variables `GCP_PROJECT_ID`, `GCP_WIF_PROVIDER`, `GCP_TF_SA` and `TF_STATE_BUCKET`. Bootstrap resources (project, budget, state bucket, WIF, `terraform-deployer` SA) come from `infra/bootstrap/bootstrap.sh`, which the user runs by hand in Cloud Shell. Never run it from here. Actions are pinned to commit SHAs.

Unresolved spec questions use the defaults in the spec's "Open questions for review": Cloud Run hosting, repo `capital-radar-live` public from Phase 0, checks every 2 h in filing season, $5/month Claude cap, a fast low-cost model, and keeping every institution that files its own 13F.

## Development environment

- Development runs on a Debian 13 e2-micro VM (1 GB RAM + 4 GB swap) with no Docker. Container builds and deploys happen only in GitHub Actions, on standard `ubuntu-latest` runners.
- The GitHub user is `julieseth`. Never write the owner's personal email address into any file. Where an author email is needed (git config, package metadata, LICENSE, `SEC_USER_AGENT` examples), use `368296288+julieseth@users.noreply.github.com`.

## How to work (from the spec)

- Work **one phase at a time**. Propose a plan for the current phase only, in plan mode, and wait for approval. Stop for review after each phase.
- Use one branch per phase (`phase-0-…`, `phase-1-pipeline`, …) and open one PR per phase. CI must pass before you ask for review.
- Before any `gcloud`, `terraform apply` or other command that creates billable resources, **show the exact command and wait for approval**.
- Never commit secrets, `.env`, the SQLite database or cached SEC files.
- **Never invent CIKs, tickers or figures.** Resolve them from EDGAR or OpenFIGI data, and ask when something can't be resolved.
- At the end of each phase, report what was built, how to verify it, each "Done when" item checked, and any open decisions.
- Keep the README current, including the "Built with Claude Code" section.
- If a spec requirement conflicts with what works in practice, stop and explain the trade-off. Don't work around it silently.

## Planned architecture

- `pipeline/`: typed Python package with CLI commands `resolve`, `fetch`, `diff`, `export`, `run --quarters N`. It ingests EDGAR into SQLite and exports static JSON (one folder per quarter: `overview.json`, `top_adds.json`, `top_exits.json`, `institutions/{cik}.json`, `stocks/{ticker}.json`, `filings_feed.json`, `summaries.json`, `meta.json`). Tracked institutions are listed in `watchlist.json`. Claude prompts go in `pipeline/prompts/`.
- `web/`: Astro (Node adapter) site that renders each page on request from the exported JSON in `DATA_DIR`, through a size-capped LRU cache; it never queries SEC. Served from Cloud Run. With `DATA_BUCKET` set it reads the pipeline's releases from Cloud Storage (`current.json` → manifest → content-addressed objects); otherwise a plain exports folder. Terraform's `web_reads_bucket` switches the live site to the bucket.
- `infra/`: Terraform for every GCP resource. The planned resources are Cloud Run (web), a Cloud Run Job (pipeline), Cloud Scheduler, Cloud Storage (JSON + SQLite), Secret Manager and Artifact Registry.
- GitHub Actions deploys through Workload Identity Federation (no JSON key files), with separate least-privilege service accounts for the web service and the pipeline job.
- Schedule: daily at 06:00 America/New_York (EDGAR daily index), plus every 2 h on weekdays during filing season, the 3 weeks before Feb 14, May 15, Aug 14 and Nov 14 (latest-filings feed). The job must be idempotent and exit fast when there's nothing new. A failed run keeps the last good data and raises an alert.
- SQLite tables: `institutions`, `filings`, `holdings`, `changes`, `securities`, `summaries`, `runs`. Column details are in the spec.

## 13F rules that change the numbers

These are easy to get subtly wrong. Each one needs a fixture-based unit test.

- Send a `User-Agent` from `SEC_USER_AGENT` on every SEC request, and stay under 10 req/s. Cache everything on disk: filing documents never expire, index files expire after 12 h. Backfills must resume after an interruption.
- Process only 13F-HR and 13F-HR/A. Skip 13F-NT.
- Amendments: read `amendmentType` in `primary_doc.xml`. RESTATEMENT replaces the original and NEW HOLDINGS adds to it. Apply them in filing order.
- Match a filing to its quarter with `reportDate` from the submissions API. Information-table file names vary, so pick the file by its content, not its name. Parse the XML without depending on namespaces.
- Resolve CIKs from the EDGAR quarterly full index (`form.idx`) and CUSIPs to tickers through OpenFIGI, which is rate-limited on the free tier and takes an optional API key.
- Normalize CUSIPs to 9 uppercase characters. Aggregate by (CUSIP, share type, put/call). Options and PRN amounts never count as stock buying.
- Status is new, increased, decreased, exited or unchanged. A change under 0.5% counts as unchanged.
- Estimated flow = share change × implied price (value ÷ shares).
- Flag a likely split when the share ratio is clean (2:1, 3:1, 10:1, …) and value barely moves. Exclude flagged splits from buy and sell counts.
- Start with 5 quarters (Q3 2025–Q3 2026). The number of quarters is a setting. Never ingest filings before Q4 2022, which report values in thousands of dollars.

## Other constraints

- Claude API: the model name comes from an environment variable. Call the API only when new filings arrive, and check a monthly spending cap in code before calling (default $5). Summaries may cite only numbers that are in the diff data, and each one is stored with its model name and date.
- Website: follow the "Design specification" in the spec (dark theme, Geist and Geist Mono, a single evergreen accent, exact color table). The mockup says "Patient Capital", but use "Capital Radar Live" everywhere. Every page shows the as-of date, "Not investment advice" and a Methodology link. AI text is labelled as written by Claude. Meet WCAG AA and score at least 90 on Lighthouse accessibility.
- Secrets go in `.env` locally (with `.env.example` committed) and in Secret Manager in the cloud. The budget alert is set at $10/month, and Cloud Run scales to zero.
- Testing: unit tests for every 13F rule and a golden-file test for the JSON exports. Python is typed, formatted and linted in CI.
