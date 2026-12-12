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

`--quarters 5` shows the last five quarters whose 45-day filing deadline has passed, and also fetches one baseline quarter before them so the oldest shown quarter has changes. Periods before Q4 2022 are refused, because those filings report values in thousands of dollars.

## Data directory (`DATA_DIR`, default `./data`, gitignored)

```
capital_radar.sqlite          institutions, filings, filing_rows, holdings, changes, securities, summaries, runs
cache/sec/...                 every SEC response; filing documents kept forever, indexes and submissions for 12 h
exports/meta.json
exports/{YYYY-Qn}/            overview, top_adds, top_exits, filings_feed, summaries,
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
| An institution is compared only when it filed for both quarters | `pipeline.py` |

Each rule has a fixture-based test in `tests/`. `tests/test_export.py` is a golden-file test; after an intended format change, run `uv run pytest --update-golden` and review the diff.
