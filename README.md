# Capital Radar Live

[![CI](https://github.com/julieseth/capital-radar-live/actions/workflows/ci.yml/badge.svg)](https://github.com/julieseth/capital-radar-live/actions/workflows/ci.yml)

Which stocks did sovereign wealth funds, public pensions, university endowments and foundations buy and sell last quarter? Capital Radar Live ([capitalradarlive.com](https://capitalradarlive.com)) answers this from their SEC 13F filings. It tracks about 45 institutions, computes quarter-over-quarter position changes, and publishes them as a static website with plain-English summaries written by Claude.

> **Not investment advice.** 13F filings are quarterly snapshots of long US-listed equity positions, published up to 45 days after quarter end. See the Methodology page for the full list of limits.

## Status

**Phase 0: repository and cloud foundations.** Nothing is deployed yet. The full plan is in [`docs/SPEC.md`](docs/SPEC.md).

| Phase | Scope | Status |
| --- | --- | --- |
| 0 | Repo, CI, GCP project, budget alert, Terraform state | In progress |
| 1 | Data pipeline, run locally | Not started |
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

Infrastructure checks, which need no cloud access:

```bash
terraform -chdir=infra fmt -check -recursive
terraform -chdir=infra init -backend=false && terraform -chdir=infra validate
```

## Cloud

Everything runs on Google Cloud, in a dedicated project with a $10/month budget alert. A one-time bootstrap script, run by hand in Cloud Shell, creates the project, budget, Terraform state bucket and Workload Identity Federation (see [`infra/bootstrap/`](infra/bootstrap/README.md)). After that, GitHub Actions runs every `terraform plan` (on pull requests) and `apply` (on merge to `main`) without stored keys.

## Built with Claude Code

This project is built by [Claude Code](https://claude.com/claude-code) from a written specification ([`docs/SPEC.md`](docs/SPEC.md)), one phase at a time:

- Claude Code proposes a plan for each phase. A human approves it before any code is written.
- Each phase is built on its own branch and lands as one pull request, which must pass CI before review.
- Commands that create billable cloud resources are shown and approved first. Cloud bootstrap is run by hand.
- The `CLAUDE.md` file records the project's rules for Claude Code, such as the 13F parsing rules, secret handling, and "never invent CIKs, tickers or figures".

## License

[MIT](LICENSE)
