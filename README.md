# Capital Radar Live

[![CI](https://github.com/julieseth/capital-radar-live/actions/workflows/ci.yml/badge.svg)](https://github.com/julieseth/capital-radar-live/actions/workflows/ci.yml)

Which stocks did sovereign wealth funds, public pensions, university endowments and foundations buy and sell last quarter? Capital Radar Live ([capitalradarlive.com](https://capitalradarlive.com)) answers this from their SEC 13F filings. It tracks 55 institutions, computes quarter-over-quarter position changes, and publishes them as a static website with plain-English summaries written by Claude.

> **Not investment advice.** 13F filings are quarterly snapshots of long US-listed equity positions, published up to 45 days after quarter end. See the Methodology page for the full list of limits.

## Status

**Phase 1: data pipeline, run locally.** Nothing is deployed yet. The full plan is in [`docs/SPEC.md`](docs/SPEC.md).

| Phase | Scope | Status |
| --- | --- | --- |
| 0 | Repo, CI, GCP project, budget alert, Terraform state | Done |
| 1 | Data pipeline, run locally | In review |
| 2 | Website, first live release | Not started |
| 3 | Pipeline in the cloud with daily updates | Not started |
| 4 | AI summaries | Not started |
| 5 | Portfolio polish and backfill | Not started |
| 6 | Optional extras | Not started |

## Repository layout

| Path | Contents |
| --- | --- |
| `pipeline/` | Typed Python package: EDGAR to SQLite to static JSON |
| `web/` | Static website that reads only the exported JSON (framework chosen in Phase 2) |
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

## Built with Claude Code

This project is built by [Claude Code](https://claude.com/claude-code) from a written specification ([`docs/SPEC.md`](docs/SPEC.md)), one phase at a time:

- Claude Code proposes a plan for each phase. A human approves it before any code is written.
- Each phase is built on its own branch and lands as one pull request, which must pass CI before review.
- Commands that create billable cloud resources are shown and approved first. Cloud bootstrap is run by hand.
- Claude Code never invents identifiers. In Phase 1 it drafted candidate institution *names*, resolved them to CIKs from the EDGAR full index, and the owner confirmed the list. When a name matched an unrelated filer, Claude Code tightened the matcher so such matches are held for review.
- Every 13F rule (amendments, CUSIP normalization, aggregation, the 0.5% threshold, split detection, options) has a fixture-based test, and a golden-file test locks down the JSON exports.
- The `CLAUDE.md` file records the project's rules for Claude Code, such as the 13F parsing rules, secret handling, and "never invent CIKs, tickers or figures".

## License

[MIT](LICENSE)
