# capital_radar

The 13F data pipeline: SEC EDGAR → SQLite → static JSON. Setup is in the repository README; settings come from `.env` (see `.env.example`).

## Commands

Run from `pipeline/` with `uv run capital-radar <command>`. Add `-v` to log every filing, or `--today YYYY-MM-DD` to pick which quarters count as complete.

| Command | What it does |
| --- | --- |
| `resolve [--write]` | Matches `watchlist.json` names against 13F-HR filers in the EDGAR quarterly full index and prints a review table. `--write` saves only unique, in-order name matches. Ambiguous or loose matches are left for a human. |
| `fetch [--quarters N]` | Downloads new 13F-HR and 13F-HR/A filings for the watchlist. Skips filings already stored, so it resumes after an interruption. |
| `diff [--quarters N]` | Rebuilds holdings (applying amendments) and quarter-over-quarter changes. |
| `export [--quarters N]` | Writes the JSON exports. |
| `run [--quarters N]` | `fetch`, `diff`, CUSIP→ticker and sector mapping, then `export`. |
| `snapshot [--out FILE]` | Packages the exports as a reproducible `exports.tar.gz` for the website and prints its SHA-256. Refuses anything but export JSON files, and any file containing an email address, the `SEC_USER_AGENT` value or a secret setting's name. |

`--quarters 5` shows the last five quarters whose 45-day filing deadline has passed, and also fetches one baseline quarter before them so the oldest shown quarter has changes. Periods before Q4 2022 are refused, because those filings report values in thousands of dollars.

## Data directory (`DATA_DIR`, default `./data`, gitignored)

```
capital_radar.sqlite          institutions, filings, filing_rows, holdings, changes, securities, summaries, runs
cache/sec/...                 every SEC response; filing documents kept forever, indexes and submissions for 12 h
exports/meta.json
exports/{YYYY-Qn}/            overview, top_adds, top_exits, filings_feed, summaries,
                              institutions_index, stocks_index (list pages and search),
                              institutions/{cik}.json, stocks/{ticker or CUSIP}.json
```

## Rules

| Rule | Where |
| --- | --- |
| User-Agent on every SEC request, under 10 requests/s, disk cache | `http.py` |
| 13F-HR and 13F-HR/A only; 13F-NT and notice reports skipped | `edgar/submissions.py`, `edgar/filing.py` |
| Quarter from the submissions API's `reportDate` | `pipeline.py` |
| Information table picked by content, parsed without namespaces | `edgar/filing.py`, `infotable.py` |
| RESTATEMENT replaces, NEW HOLDINGS adds, in filing order | `amendments.py` |
| CUSIP to 9 upper-case characters; aggregate by CUSIP, share type, put/call | `infotable.py` |
| new / increased / decreased / exited / unchanged (< 0.5%) | `diff.py` |
| Flow = share change × implied price (value ÷ shares) | `diff.py` |
| Split flag: clean k:1 or 1:k share ratio with value within 0.8–1.25×; not counted as a buy or sell | `diff.py` |
| Options and PRN rows never count as stock buying | `diff.py`, `export.py` |
| Confidential-treatment placeholder rows (CUSIP `000000000`) are not positions; a quarter with no disclosed holdings is withheld | `infotable.py`, `pipeline.py` |
| An institution is compared only when it disclosed holdings for both quarters | `pipeline.py` |
| CUSIP change: an exit and a new position with the same 6-character issuer code or normalized issuer name are one continuing position | `diff.py` |
| Likely acquisition: ≥75% of a stock's prior holders (at least 4) exit it; not counted as selling | `diff.py` |
| Likely spin-off: a brand-new security opened by ≥4 institutions whose issuer filed a Form 10 / 20-F registration in the prior 12 months; not counted as buying | `diff.py`, `sectors.py` |
| Tickers come only from US listings; a delisted stock keeps no ticker and is keyed by CUSIP | `figi.py` |
| CUSIPs that start with a letter are CINS numbers (non-US issuers) and are looked up as `ID_CINS` | `figi.py` |
| Sector from the issuer's SIC code; health insurers (SIC 6324) are Health Care, as in GICS | `sic_sectors.json`, `sectors.py` |
| A filing whose cover page reports holdings but whose table holds only a placeholder is flagged `table_missing`, not treated as withheld | `export.py` |

Each rule has a fixture-based test in `tests/`. `tests/test_export.py` is a golden-file test; after an intended format change, run `uv run pytest --update-golden` and review the diff.
