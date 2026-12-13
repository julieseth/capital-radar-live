# Capital Radar Live: build specification

Dec 12, 2026 · @Bobby

## Overview

Capital Radar Live (capitalradarlive.com) is a public website that shows which stocks sovereign wealth funds, public pensions, university endowments and foundations bought and sold each quarter, based on their SEC 13F filings. It is a portfolio project meant to show skills in finance data, AI and cloud engineering. Claude Code builds it in seven phases (0 to 6), each one deployable on its own.

**Goals**

- Ingest 13F filings from SEC EDGAR for a curated list of about 45 institutions and compute quarter-over-quarter position changes.
- Publish a dashboard, institution pages and stock pages, matching the approved sidebar-layout mockup.
- Generate plain-English quarterly and per-institution summaries with the Claude API.
- Check SEC EDGAR for new filings every morning, and every 2 hours during filing season, so each filing appears on the site within hours.
- Run on Google Cloud, with all code public on GitHub, clean enough to list on a resume.

**Non-goals for the first release**

- Investment advice, trading signals or performance claims.
- Real-time data: 13F filings are quarterly snapshots published up to 45 days after quarter end.
- User accounts, paid tiers or personal watchlists.
- Holdings run by outside managers on an institution's behalf; these appear in the managers' filings, not the institution's.
- Filings before Q4 2022, which report values in thousands of dollars instead of whole dollars.

## Data sources and 13F rules

All holdings data comes from free SEC EDGAR endpoints; tickers come from OpenFIGI. The pipeline must follow the rules below exactly, because each one changes the numbers shown on the site.

| Source | Used for | Notes |
| --- | --- | --- |
| EDGAR quarterly full index (`full-index/YYYY/QTRn/form.idx`) | Resolving institution names to CIKs | Lists every 13F-HR filer that quarter |
| EDGAR daily index (`daily-index/.../form.YYYYMMDD.idx`) | Detecting new filings each day | Small file; checked every morning. During filing season, intraday runs also read EDGAR's latest-filings feed for 13F-HR |
| Submissions API (`data.sec.gov/submissions/CIK##########.json`) | Listing each filer's 13F filings and periods | Use `reportDate` to match a filing to its quarter |
| Filing folder (`Archives/edgar/data/{cik}/{accession}/index.json`) | Finding the information-table XML and `primary_doc.xml` | File names vary; pick by content, not name |
| OpenFIGI mapping API | CUSIP to ticker | Free tier is rate-limited; optional API key |
| Claude API | Summaries | Model name set by environment variable |

**Rules the pipeline must follow**

1. Send a `User-Agent` header with a name and email (from `SEC_USER_AGENT`) on every SEC request, and stay under 10 requests per second.
2. Cache every response on disk; treat filing documents as permanent and index files as expiring after 12 hours.
3. Process 13F-HR and 13F-HR/A only; skip 13F-NT notices, which hold no positions.
4. Amendments: read `amendmentType` in `primary_doc.xml`. RESTATEMENT replaces the original; NEW HOLDINGS adds rows to it; apply them in filing order.
5. Parse information tables without depending on XML namespaces. Fields: issuer, class, CUSIP, value, shares or principal amount, share type (SH or PRN), put/call.
6. Normalize CUSIPs to 9 characters, upper case.
7. Aggregate rows by CUSIP, share type and put/call. Options and principal amounts never count as stock buying.
8. Classify each position as new, increased, decreased, exited or unchanged; a change under 0.5% counts as unchanged.
9. Estimated dollar flow = share change × quarter-end price implied by the filing (value ÷ shares).
10. Flag a likely stock split when shares change by a clean ratio (2:1, 3:1, 10:1 and so on) while value barely moves; exclude it from buy and sell counts.
11. History: start with 5 quarters (Q3 2025 to Q3 2026). The number of quarters is a setting so history can be backfilled later.

**Known limits to show on the Methodology page:** long US-listed equities only, no short positions, up to 45 days of delay, positions can be hidden under confidential treatment, and outside managers' holdings are not included.

## Architecture

A scheduled Cloud Run Job pulls filings from SEC EDGAR, writes JSON to Cloud Storage, and the website on Cloud Run reads it. GitHub Actions builds and deploys both with no stored keys.

```mermaid
flowchart LR
  subgraph EXT[External services]
    EDGAR[SEC EDGAR<br/>13F filings]
    FIGI[OpenFIGI<br/>CUSIP to ticker]
    CLAUDE[Claude API<br/>Summaries]
  end
  subgraph GH[GitHub]
    REPO[Repository<br/>Code and tests] --> ACT[GitHub Actions<br/>CI and deploys]
    TF[Terraform<br/>Infra as code]
  end
  subgraph GCP[Google Cloud]
    SCHED[Cloud Scheduler<br/>Daily + every 2 h in season] --> JOB[13F pipeline<br/>Cloud Run Job]
    SECRETS[Secret Manager<br/>API keys] --> JOB
    JOB --> STORE[Cloud Storage<br/>JSON + SQLite]
    STORE --> WEB[Website<br/>Cloud Run]
    AR[Artifact Registry<br/>Images] --> WEB
  end
  EDGAR --> JOB
  FIGI --> JOB
  CLAUDE --> JOB
  ACT -- keyless deploy --> GCP
  USERS[Visitors<br/>capitalradarlive.com] --> WEB
```

The scheduler starts the job each morning and every 2 hours in filing season; the job reads its API keys from Secret Manager, and Terraform in the repo defines every cloud resource.

## Data model and output files

The pipeline stores everything in one SQLite database and exports static JSON files that the website reads; the site never queries SEC directly.

**SQLite tables**

| Table | One row per | Key columns |
| --- | --- | --- |
| `institutions` | Tracked institution | `cik`, `label`, `category` (sovereign wealth, public pension, endowment, foundation), `edgar_name` |
| `filings` | 13F filing | `accession`, `cik`, `form`, `period`, `filed_date`, `amendment_type`, `report_type` |
| `holdings` | Aggregated position per institution and quarter | `cik`, `period`, `cusip`, `share_type`, `put_call`, `issuer`, `shares`, `value_usd` |
| `changes` | Position change between two quarters | `cik`, `period`, `cusip`, `status`, `prev_shares`, `curr_shares`, `pct_change`, `est_flow_usd`, `split_flag` |
| `securities` | CUSIP | `cusip`, `ticker`, `name`, `sector` |
| `summaries` | AI summary | `scope` (quarter or institution), `key`, `period`, `text`, `model`, `created_at` |
| `runs` | Pipeline run | `started_at`, `new_filings`, `status`, `error` |

**JSON exports (one folder per quarter)**

| File | Contents | Page that uses it |
| --- | --- | --- |
| `overview.json` | Headline counts, filing activity by week, net buying by sector | Dashboard |
| `top_adds.json` | Stocks ranked by number of buyers, with buyer mix and net flow | Dashboard, Stocks |
| `top_exits.json` | Stocks with the most full exits | Dashboard, Stocks |
| `institutions/{cik}.json` | One institution's changes, sector shifts and filing history | Institution page |
| `stocks/{ticker}.json` | Every tracked holder of one stock and their changes | Stock page |
| `filings_feed.json` | Latest filings, newest first | Dashboard |
| `summaries.json` | Claude-written quarter and institution summaries | Dashboard, Institution page |
| `meta.json` | Last sync time, quarters available, data version | Every page |

## Phased delivery plan

The build runs in seven phases, and the site is first live at the end of Phase 2. Every later phase ships to production on its own. Claude Code stops after each phase for review; a phase is done only when every item under "Done when" is true.

### Phase 0: Repository and cloud foundations

- **Build:** public GitHub repo with folders `pipeline/`, `web/`, `infra/`, `docs/`; `.gitignore` covering `.env`, caches and the database; `.env.example`; MIT license; README skeleton; pull-request template.
- **Build:** GitHub Actions workflow that lints and runs tests on every pull request.
- **Build:** Google Cloud project, billing budget alert at $10/month, Terraform state bucket.
- **Deploy:** nothing public yet.
- **Done when:** CI passes on an empty test suite, no secrets appear in the repo, and the budget alert exists.

### Phase 1: Data pipeline, run locally

- **Build:** Python package with commands `resolve`, `fetch`, `diff`, `export`, and `run --quarters 5`.
- **Build:** `watchlist.json` with about 45 institutions; CIKs resolved from the EDGAR full index and printed for review.
- **Build:** every rule in "Data sources and 13F rules", SQLite storage, JSON exports, CUSIP-to-ticker mapping.
- **Build:** unit tests using small fixture files: a form index, a submissions file, a filing index, information tables with an amendment, an option row and a stock split.
- **Deploy:** nothing public; outputs stay local.
- **Done when:** a full run finishes for 5 quarters, tests cover each rule, and I have confirmed the resolved watchlist.

### Phase 2: Website, first live release

- **Build:** static website reading the Phase 1 JSON: Dashboard, Institution page, Stock page, Methodology, How I Built This.
- **Build:** design per "Design specification"; works on phones; "Sample data" badge removed once real data is in.
- **Build:** Dockerfile, Terraform for Artifact Registry and the hosting service, and a GitHub Actions deploy on merge to `main` using Workload Identity Federation.
- **Deploy:** site live at https://capitalradarlive.com (Cloud Run domain mapping with managed HTTPS; www redirects to the main domain), using a committed data snapshot. I register the domain and add the DNS records Claude Code gives me.
- **Done when:** capitalradarlive.com loads every page over HTTPS, numbers match the JSON, and Lighthouse accessibility scores at least 90.

### Phase 3: Pipeline in the cloud with daily updates

- **Build:** pipeline container deployed as a Cloud Run Job; Cloud Scheduler runs it daily at 06:00 America/New\_York, plus every 2 hours on weekdays during filing season (the three weeks before each 13F deadline: Feb 14, May 15, Aug 14, Nov 14).
- **Build:** the morning run checks the EDGAR daily index and intraday runs check the latest-filings feed; both, processes only new filings from the watchlist, writes JSON to Cloud Storage, and exits fast when nothing is new.
- **Build:** website reads data from the bucket instead of the repo snapshot; secrets come from Secret Manager.
- **Build:** log-based alert when a run fails.
- **Deploy:** daily job live.
- **Done when:** three scheduled runs in a row succeed, a rerun of the same day changes nothing, and a forced failure sends an alert.

### Phase 4: AI summaries

- **Build:** summary step that calls the Claude API for the quarter and for each institution with a new filing; prompts kept in `pipeline/prompts/`.
- **Build:** summaries cite only numbers present in the diff data; each stored with its model name and date.
- **Build:** a monthly spending cap check before calling the API.
- **Deploy:** summaries appear on the Dashboard and Institution pages.
- **Done when:** every summary on the site matches its underlying numbers in a spot check of 5, and a day with no new filings makes no API calls.

### Phase 5: Portfolio polish and backfill

- **Build:** history extended to 12 quarters; streaks such as "added for 6 straight quarters"; Stock page history chart.
- **Build:** README with screenshots, a Mermaid architecture diagram, setup and deploy steps, data limits, and a "Built with Claude Code" section; CI status badge.
- **Build:** site metadata for sharing: page titles, descriptions and a social preview image for capitalradarlive.com.
- **Done when:** the README lets a stranger run the project locally in under 15 minutes.

### Phase 6: Optional extras

- "Ask about this quarter" box backed by a small Cloud Run endpoint that calls the Claude API, with rate limiting.
- Schedule 13D and 13G filings for faster signals between quarters.
- Daily prices to show performance since quarter end.

## Design specification

The site follows the approved sidebar-layout mockup ([design canvas](https://claude.ai/artifact/Cu2Uj7BZ2CyjioMFLkFdb2)): a dark, high-contrast dashboard with Geist typography and a single evergreen accent. The mockup still shows the working name "Patient Capital"; use "Capital Radar Live" everywhere instead. Screenshots of the Overview and Institution pages are in `docs/design/`.

**Layout**

- Left sidebar (about 224 px): logo with the name "Capital Radar Live" and the line "13F intelligence", "Research" links (Overview, 13F Filings, Institutions, Stocks, Sector Analysis, AI Research), "Platform" links (Data Pipeline, Methodology, How I Built This), status block at the bottom. On phones it collapses into a menu.
- Top bar: breadcrumb, search box for ticker or institution with a "/" shortcut, "Sample data" pill until real data is live.
- Dashboard order: live-sync pill and two-tone headline; four headline cards with sparklines; filing-activity chart beside net buying by sector; most-added stocks table beside the AI briefing card; footer.
- Institution page: badge, name, filing line, EDGAR and Export CSV buttons; four headline cards; position-changes table with tabs beside one card holding the AI briefing, sector weight changes and filing history.

**Type**

| Use | Font | Size and weight |
| --- | --- | --- |
| Page headline | Geist | 44–48 px, 600, letter-spacing −0.035em; second line dimmed |
| Card titles | Geist | 18 px, 600, letter-spacing −0.02em |
| Headline numbers | Geist | 34 px, 600 |
| Body and tables | Geist | 13–16 px, 400–500 |
| Figures in tables, dates | Geist Mono | 12–14 px |
| Labels and pills | Geist | 12 px, 500, sentence case (no letter-spaced capitals) |

**Color**

| Role | Value |
| --- | --- |
| Page background | #05070B, with a faint evergreen glow at top right |
| Cards | gradient #151B27 to #0D1118, border #262F3F, radius 14 px, soft shadow, thin top highlight |
| Text: primary / secondary / muted | #F7F8FA / #CBD0DA / #9AA2B1 |
| Accent (evergreen, used for nothing else) | fills #22A06F to #0F6243 with glow; text and links #9FE3C4 |
| Increase | #3EE6A0 |
| Decrease | #FF6B81 |
| Sovereign wealth series, new positions | #FFC24B |
| Public pensions series | #B48CFF |
| Endowments series | #8DB4F2 |
| Foundations series | #77839A |

**Behaviour**

- Status tags read New, Increased, Decreased, Exited and Split adjusted.
- Every number links to the row or filing it came from; every page shows the data's "as of" date.
- Meets WCAG AA contrast; every control is keyboard-reachable; charts have text alternatives.

## Non-functional requirements

These apply to every phase; a phase that breaks one is not done.

| Area | Requirement |
| --- | --- |
| Secrets | No keys in code, Git history or logs. Locally in `.env`; in the cloud in Secret Manager. GitHub secret scanning turned on. |
| Cloud access | GitHub deploys through Workload Identity Federation, no JSON key files. Separate least-privilege service accounts for the website and the pipeline job. |
| Cost | Budget alert at $10/month. Cloud Run scales to zero. Claude API calls only when new filings arrive, with a monthly cap checked in code. |
| SEC etiquette | Declared User-Agent, under 10 requests per second, everything cached; a full backfill is resumable after an interruption. |
| Reliability | Daily job is idempotent: rerunning a day changes nothing. A failed run leaves the last good data on the site and raises an alert. |
| Testing | Unit tests for every 13F rule using fixture files; a golden-file test for the JSON exports; CI must pass before merge. |
| Accessibility | WCAG AA contrast, keyboard navigation, text alternatives for charts, Lighthouse accessibility at least 90. |
| Performance | Pages load in under 2 seconds on a typical connection; JSON files are compressed and cached. |
| Transparency | Every page shows the data's as-of date, a "Not investment advice" note, and a link to Methodology. AI text is labelled as written by Claude. |
| Code quality | Typed Python, formatted and linted in CI; small commits with clear messages; one pull request per phase. |

## Open questions for review

Settle these before handing the spec to Claude Code; the defaults in brackets apply if left open.

- [ ] Domain capitalradarlive.com registered, with access to its DNS settings before Phase 2? \[I register it\]
- [ ] Website hosting: Cloud Run or Firebase Hosting? \[Cloud Run, so Phase 6's endpoint fits without a second service\]
- [ ] Web framework: Next.js static export or Astro? \[Claude Code recommends one in Phase 2 and explains why\]
- [ ] Check frequency in filing season: every 2 hours, or once a day only? \[every 2 hours\]
- [ ] Final institution list: which of the \~45 to keep after reviewing the resolved CIKs? \[all that file their own 13F\]
- [ ] Monthly spending limit for the Claude API? \[$5\]
- [ ] Which Claude model for summaries? \[set by environment variable; start with a fast, low-cost model\]
- [ ] GitHub repo name and whether it is public from day one. \[capital-radar-live, public from Phase 0\]

## Working instructions for Claude Code

Claude Code works one phase at a time and stops for approval between phases. Copy this section and the rest of the spec into the repo as `docs/SPEC.md`, and summarize it in `CLAUDE.md`.

1. Read this whole spec first. Propose a plan for the current phase only, in plan mode, and wait for approval.
2. Work on a branch per phase (`phase-1-pipeline` and so on) and open a pull request when the phase is done.
3. Write tests alongside code; CI must pass before asking for review.
4. Before any `gcloud`, `terraform apply` or other command that creates billable cloud resources, show the exact command and wait for approval.
5. Never commit secrets, the SQLite database or cached SEC files.
6. Never invent CIKs, tickers or figures. Resolve them from data, and ask when something cannot be resolved.
7. At the end of each phase, report: what was built, how to verify it, each "Done when" item checked, and anything that needs a decision.
8. Keep the README current as features land, including the "Built with Claude Code" section describing how the work was done.
9. If a requirement here conflicts with what works in practice, stop and explain the trade-off rather than working around it silently.
