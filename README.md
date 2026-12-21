# Capital Radar Live

[![CI](https://github.com/julieseth/capital-radar-live/actions/workflows/ci.yml/badge.svg)](https://github.com/julieseth/capital-radar-live/actions/workflows/ci.yml)

Which stocks did sovereign wealth funds, public pensions, university endowments and foundations buy and sell last quarter? Capital Radar Live ([capitalradarlive.com](https://capitalradarlive.com)) answers this from their SEC 13F filings. It tracks 55 institutions, computes quarter-over-quarter position changes, and publishes them on a website, with plain-English summaries written by Claude from Phase 4.

> **Not investment advice.** 13F filings are quarterly snapshots of long US-listed equity positions, published up to 45 days after quarter end. See the Methodology page for the full list of limits.

## Status

**Phase 3: pipeline in the cloud with daily updates.** A scheduled Cloud Run job checks SEC EDGAR every morning, and every 2 hours in filing season, and publishes new data to Cloud Storage, which the website reads. The full plan is in [`docs/SPEC.md`](docs/SPEC.md).

| Phase | Scope | Status |
| --- | --- | --- |
| 0 | Repo, CI, GCP project, budget alert, Terraform state | Done |
| 1 | Data pipeline, run locally | Done |
| 2 | Website, first live release | Done |
| 3 | Pipeline in the cloud with daily updates | In review |
| 4 | AI summaries | Not started |
| 5 | Portfolio polish and backfill | Not started |
| 6 | Optional extras | Not started |

## Repository layout

| Path | Contents |
| --- | --- |
| `pipeline/` | Typed Python package: EDGAR to SQLite to static JSON |
| `web/` | Astro website that renders the exported JSON on request and never contacts SEC |
| `infra/` | Terraform for every GCP resource, plus the one-time [`bootstrap/`](infra/bootstrap/README.md) script |
| `docs/` | Specification and design mockups |

## Local setup

Requires [uv](https://docs.astral.sh/uv/) and, for infrastructure checks, [Terraform](https://developer.hashicorp.com/terraform) 1.9 or later.

```bash
cp .env.example .env              # then fill in SEC_USER_AGENT with a reachable email
cd pipeline
uv sync                           # creates .venv with Python and dev tools
uv run ruff check && uv run ruff format --check && uv run mypy && uv run pytest
```

Run the pipeline (from `pipeline/`). Data, the SEC cache and exports go to `DATA_DIR` (default `pipeline/data/`, never committed):

```bash
uv run capital-radar resolve          # match watchlist names to CIKs (prints a table to review)
uv run capital-radar run --quarters 5 # fetch, diff, map tickers and sectors, export JSON
```

See [`pipeline/README.md`](pipeline/README.md) for every command and the data rules.

Run the website (from `web/`, Node 22.23 or later) on the exported data:

```bash
npm ci
npm run build
DATA_DIR=../pipeline/data/exports npm start      # http://localhost:4321
npm run check && npm run format:check && npm test # type-check, format, tests (tests need the build)
```

See [`web/README.md`](web/README.md) for how pages read data, the cache, and deploys.

Infrastructure checks, which need no cloud access:

```bash
terraform -chdir=infra fmt -check -recursive
terraform -chdir=infra init -backend=false && terraform -chdir=infra validate
```

## Data and its limits

Holdings come from SEC EDGAR 13F-HR filings; tickers from OpenFIGI; sectors from each issuer's SEC SIC code, mapped to broad sectors (an approximation of GICS). 13F data covers long US-listed equities only, with no short positions, up to 45 days of delay, positions that may be hidden under confidential treatment, and no holdings run by outside managers on an institution's behalf. Dollar flows are estimates: share change times the quarter-end price implied by the filing.

Corporate actions are separated from trading where the data allows: stock splits, CUSIP changes, likely acquisitions and likely spin-offs are flagged and not counted as buying or selling, and quarters whose holdings are withheld under confidential treatment are not compared. Shares received by holders of an acquired company in a stock-for-stock merger still appear as an increase in the acquirer.

## Cloud

Everything runs on Google Cloud, in a dedicated project with a $10/month budget alert. A one-time bootstrap script, run by hand in Cloud Shell, creates the project, budget, Terraform state bucket and Workload Identity Federation (see [`infra/bootstrap/`](infra/bootstrap/README.md)). After that, GitHub Actions runs every `terraform plan` (on pull requests) and `apply` (on merge to `main`) without stored keys.

The website is a Cloud Run service that scales to zero, at [capitalradarlive.com](https://capitalradarlive.com) through Cloud Run domain mapping with managed HTTPS (`www` redirects to the main domain). The two domain mappings are made once by hand with gcloud, because Cloud Run requires a verified domain owner and Search Console does not accept a service account ([steps](infra/bootstrap/README.md#domain-mappings-by-hand-once)). On each merge to `main` that touches `web/`, [`deploy-web.yml`](.github/workflows/deploy-web.yml) downloads the data snapshot pinned in [`web/snapshot.json`](web/snapshot.json) (a GitHub release asset made by `capital-radar snapshot`), checks its SHA-256, builds the image, pushes it to Artifact Registry and deploys it. It authenticates as `web-deployer`, which can only push that image and deploy that one service; the site itself runs as `web-runtime`, whose only access is reading the data bucket.

The pipeline runs as a Cloud Run job ([`infra/pipeline.tf`](infra/pipeline.tf)), started by Cloud Scheduler every morning at 06:00 New York time and every 2 hours from 08:00 to 22:00. The morning run reads EDGAR's daily index; the 2-hourly runs read the latest-filings feed, and do so only on weekdays in filing season (the three weeks before each 13F deadline), stopping within seconds otherwise. A run fetches only new filings from tracked institutions, then publishes a release to the data bucket: changed files are stored once under their content hash, a manifest lists the release, and `current.json` is switched last, so the website always serves one complete release and a run that fails part-way leaves the last good data in place. A rerun with nothing new changes no data. Failed runs, errors in the logs and 12 hours without a successful run each send an email alert. The job's secrets (the SEC user agent, an optional OpenFIGI key) live in Secret Manager; [`deploy-pipeline.yml`](.github/workflows/deploy-pipeline.yml) builds and deploys the job's image as `pipeline-deployer` on merges to `main`.

## Built with Claude Code

This project is built by [Claude Code](https://claude.com/claude-code) from a written specification ([`docs/SPEC.md`](docs/SPEC.md)), one phase at a time:

- Claude Code proposes a plan for each phase. A human approves it before any code is written.
- Each phase is built on its own branch and lands as one pull request, which must pass CI before review.
- Commands that create billable cloud resources are shown and approved first. Cloud bootstrap is run by hand.
- Claude Code never invents identifiers. In Phase 1 it drafted candidate institution *names*, resolved them to CIKs from the EDGAR full index, and the owner confirmed the list. When a name matched an unrelated filer, Claude Code tightened the matcher so such matches are held for review.
- Every 13F rule (amendments, CUSIP normalization, aggregation, the 0.5% threshold, split detection, options) has a fixture-based test, and a golden-file test locks down the JSON exports.
- In Phase 2 Claude Code chose the web framework (Astro, rendering on request so new data needs no rebuild) and explained the trade-off against a fully static build before writing it. Checking real data before building pages turned up two pipeline bugs that tests built from the spec could not have caught: CUSIPs of non-US issuers (CINS numbers) were looked up the wrong way, leaving 985 securities without tickers, and some filings carry an empty holdings table behind a full cover page. Both became rules with tests.
- In Phase 3 Claude Code checked both EDGAR sources for new filings against live responses before designing the job, measured a full run (11 minutes, about 600 requests) to justify a fast path that reads one index or feed instead, and found that new filings would have stayed hidden until each quarter's deadline, which led to the "in progress" quarter. When a cloud limit got in the way of the plan (alerts cannot wait more than 23.5 hours for a missing signal), it said so and adjusted the schedule rather than dropping the check.
- The website's tests start the built server on the golden exports and check that every page shows the numbers in the JSON, and CI fails if Lighthouse accessibility drops below 90.
- The `CLAUDE.md` file records the project's rules for Claude Code, such as the 13F parsing rules, secret handling, and "never invent CIKs, tickers or figures".

## License

[MIT](LICENSE)
