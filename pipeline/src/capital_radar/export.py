"""Static JSON exports read by the website.

Layout under the export directory:

    meta.json
    {YYYY-Qn}/overview.json, top_adds.json, top_exits.json, filings_feed.json,
              summaries.json, institutions/{cik}.json, stocks/{key}.json,
              institutions_index.json, stocks_index.json (list pages and search)

Output is deterministic: keys are sorted and rows have a stable order, so a
rerun on the same data writes identical files (apart from meta.json's
`generated_at`).
"""

from __future__ import annotations

import json
import re
import shutil
import sqlite3
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from capital_radar.edgar.filing import folder_url
from capital_radar.quarters import Quarter
from capital_radar.sectors import OTHER
from capital_radar.watchlist import CATEGORIES

DATA_VERSION = 1
TOP_N = 50
STOCK_STATUSES = ("new", "increased", "decreased", "exited", "unchanged")

JSON = dict[str, Any]


@dataclass(frozen=True)
class Security:
    cusip: str
    key: str
    ticker: str | None
    name: str | None
    sector: str


def _round(value: float | None, places: int = 6) -> float | None:
    return None if value is None else round(value, places)


def write_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    path.write_text(text + "\n")


def slug(ticker: str) -> str:
    return re.sub(r"[^A-Z0-9.-]+", "-", ticker.upper()).strip("-")


def load_securities(conn: sqlite3.Connection) -> dict[str, Security]:
    """Every CUSIP held, with a file key: the ticker, or the CUSIP when unmapped."""
    rows = list(
        conn.execute(
            "SELECT DISTINCT h.cusip, s.ticker, s.name, s.sector FROM holdings h "
            "LEFT JOIN securities s ON s.cusip = h.cusip ORDER BY h.cusip"
        )
    )
    tickers = Counter(slug(r["ticker"]) for r in rows if r["ticker"])
    out: dict[str, Security] = {}
    for r in rows:
        ticker = r["ticker"]
        if ticker and tickers[slug(ticker)] == 1:
            key = slug(ticker)
        elif ticker:
            key = f"{slug(ticker)}-{r['cusip']}"
        else:
            key = r["cusip"]
        out[r["cusip"]] = Security(r["cusip"], key, ticker, r["name"], r["sector"] or OTHER)
    return out


def _institutions(conn: sqlite3.Connection) -> dict[int, sqlite3.Row]:
    return {r["cik"]: r for r in conn.execute("SELECT * FROM institutions ORDER BY cik")}


def _filing_json(f: sqlite3.Row, inst: sqlite3.Row | None, rows_value_usd: int) -> JSON:
    period = date.fromisoformat(f["period"])
    return {
        "accession": f["accession"],
        "cik": f["cik"],
        "institution": inst["label"] if inst else None,
        "category": inst["category"] if inst else None,
        "form": f["form"],
        "period": f["period"],
        "quarter": Quarter.from_period(period).label,
        "filed_date": f["filed_date"],
        "amendment_type": f["amendment_type"],
        "report_type": f["report_type"],
        "url": folder_url(f["cik"], f["accession"]) + "/",
        # Cover-page totals as filed, next to what the information table held.
        "table_entry_total": f["table_entry_total"],
        "table_value_total": f["table_value_total"],
        "row_count": f["row_count"],
        "rows_value_usd": rows_value_usd,
        "table_missing": _table_missing(f, rows_value_usd),
    }


def _table_missing(f: sqlite3.Row, rows_value_usd: int) -> bool:
    """The cover page reports holdings worth something, but the information table
    holds nothing of value (only a placeholder row, or no rows at all).

    This is not confidential treatment of the whole table, whose cover page
    totals are zero as well. Filers usually correct it with an amendment.
    """
    return bool((f["table_value_total"] or 0) > 0 and rows_value_usd == 0)


def _week_start(day: str) -> str:
    d = date.fromisoformat(day)
    return (d - timedelta(days=d.weekday())).isoformat()


class Exporter:
    def __init__(
        self,
        conn: sqlite3.Connection,
        quarters: list[Quarter],
        in_progress: Quarter | None = None,
    ) -> None:
        self.conn = conn
        self.quarters = quarters
        self.in_progress = in_progress if in_progress in quarters else None
        self.institutions = _institutions(conn)
        self.securities = load_securities(conn)
        self.rows_value = {
            r[0]: r[1] or 0
            for r in conn.execute(
                "SELECT accession, SUM(value_usd) FROM filing_rows GROUP BY accession"
            )
        }

    def _filing_json(self, f: sqlite3.Row, inst: sqlite3.Row | None) -> JSON:
        return _filing_json(f, inst, self.rows_value.get(f["accession"], 0))

    def _rows(self, table: str, period: str, cik: int | None) -> list[sqlite3.Row]:
        sql = f"SELECT * FROM {table} WHERE period = ?"
        args: tuple[str | int, ...] = (period,)
        if cik is not None:
            sql += " AND cik = ?"
            args = (period, cik)
        return list(self.conn.execute(sql + " ORDER BY cik, cusip, share_type, put_call", args))

    def _changes(self, period: str, cik: int | None = None) -> list[sqlite3.Row]:
        return self._rows("changes", period, cik)

    def _holdings(self, period: str, cik: int | None = None) -> list[sqlite3.Row]:
        return self._rows("holdings", period, cik)

    def _filings(self, period: str | None = None) -> list[sqlite3.Row]:
        sql = "SELECT * FROM filings"
        args: tuple[str, ...] = ()
        if period is not None:
            sql += " WHERE period = ?"
            args = (period,)
        return list(self.conn.execute(sql + " ORDER BY filed_date DESC, accession DESC", args))

    # -- headline numbers ---------------------------------------------------

    def headline(self, quarter: Quarter) -> JSON:
        period = quarter.period.isoformat()
        changes = [c for c in self._changes(period) if _is_stock(c)]
        holdings = [h for h in self._holdings(period) if _is_stock(h)]
        filed = {f["cik"] for f in self._filings(period)}
        return {
            "quarter": quarter.label,
            "institutions_filed": len(filed & set(self.institutions)),
            "institutions_compared": len({c["cik"] for c in changes}),
            "new_positions": sum(1 for c in changes if c["status"] == "new" and not _excluded(c)),
            "exits": sum(1 for c in changes if c["status"] == "exited" and not _excluded(c)),
            "buys": sum(1 for c in changes if _is_buy(c)),
            "sells": sum(1 for c in changes if _is_sell(c)),
            "net_flow_usd": sum(c["est_flow_usd"] or 0 for c in changes),
            "total_value_usd": sum(h["value_usd"] for h in holdings),
        }

    # -- per-quarter files --------------------------------------------------

    def overview(self, quarter: Quarter) -> JSON:
        period = quarter.period.isoformat()
        weeks = Counter(_week_start(f["filed_date"]) for f in self._filings(period))
        sector_flow: dict[str, dict[str, int]] = defaultdict(lambda: {"buy": 0, "sell": 0})
        for c in self._changes(period):
            flow = c["est_flow_usd"]
            if not _is_stock(c) or flow is None:
                continue
            sector = self.securities[c["cusip"]].sector
            sector_flow[sector]["buy" if flow > 0 else "sell"] += flow
        history = [self.headline(q) for q in self.quarters if q <= quarter]
        return {
            "quarter": quarter.label,
            "period": period,
            "institutions_tracked": len(self.institutions),
            "headline": self.headline(quarter),
            "history": history,
            "filings_by_week": [{"week_start": w, "filings": n} for w, n in sorted(weeks.items())],
            "net_flow_by_sector": sorted(
                (
                    {
                        "sector": s,
                        "buy_flow_usd": v["buy"],
                        "sell_flow_usd": v["sell"],
                        "net_flow_usd": v["buy"] + v["sell"],
                    }
                    for s, v in sector_flow.items()
                ),
                key=lambda r: (-r["net_flow_usd"], r["sector"]),
            ),
        }

    def stock_rollup(self, quarter: Quarter) -> dict[str, JSON]:
        """Per stock: buyer, seller and exit counts, mix by category, net flow."""
        out: dict[str, JSON] = {}
        for c in self._changes(quarter.period.isoformat()):
            if not _is_stock(c):
                continue
            sec = self.securities[c["cusip"]]
            row = out.setdefault(
                sec.key,
                {
                    **self._security_json(sec, c["issuer"]),
                    "buyers": 0,
                    "new_positions": 0,
                    "sellers": 0,
                    "exits": 0,
                    "holders": 0,
                    "split_adjusted": 0,
                    "corporate_actions": 0,
                    "buyer_mix": dict.fromkeys(CATEGORIES, 0),
                    "exit_mix": dict.fromkeys(CATEGORIES, 0),
                    "net_flow_usd": 0,
                },
            )
            category = self.institutions[c["cik"]]["category"]
            if c["curr_shares"] > 0:
                row["holders"] += 1
            if c["split_flag"]:
                row["split_adjusted"] += 1
            if c["corp_action"]:
                row["corporate_actions"] += 1
            if _is_buy(c):
                row["buyers"] += 1
                row["buyer_mix"][category] += 1
                if c["status"] == "new":
                    row["new_positions"] += 1
            if _is_sell(c):
                row["sellers"] += 1
                if c["status"] == "exited":
                    row["exits"] += 1
                    row["exit_mix"][category] += 1
            row["net_flow_usd"] += c["est_flow_usd"] or 0
        return out

    def top_adds(self, rollup: Mapping[str, JSON], quarter: Quarter) -> JSON:
        ranked = sorted(
            (r for r in rollup.values() if r["buyers"] > 0),
            key=lambda r: (-r["buyers"], -r["net_flow_usd"], r["key"]),
        )
        return {"quarter": quarter.label, "stocks": ranked[:TOP_N]}

    def top_exits(self, rollup: Mapping[str, JSON], quarter: Quarter) -> JSON:
        ranked = sorted(
            (r for r in rollup.values() if r["exits"] > 0),
            key=lambda r: (-r["exits"], r["net_flow_usd"], r["key"]),
        )
        return {"quarter": quarter.label, "stocks": ranked[:TOP_N]}

    def _security_json(self, sec: Security, issuer: str) -> JSON:
        return {
            "key": sec.key,
            "ticker": sec.ticker,
            "cusip": sec.cusip,
            "name": sec.name or issuer,
            "sector": sec.sector,
        }

    def institution(self, cik: int, quarter: Quarter) -> JSON:
        inst = self.institutions[cik]
        period = quarter.period.isoformat()
        prev_period = quarter.previous().period.isoformat()
        changes = self._changes(period, cik)
        holdings = self._holdings(period, cik)
        stock_changes = [c for c in changes if _is_stock(c)]
        status_counts = Counter(c["status"] for c in stock_changes if not _excluded(c))
        filings = [
            self._filing_json(f, inst)
            for f in self.conn.execute(
                "SELECT * FROM filings WHERE cik = ? ORDER BY filed_date DESC, accession DESC",
                (cik,),
            )
        ]
        disclosed = sum(h["value_usd"] for h in holdings) > 0
        return {
            "cik": cik,
            "label": inst["label"],
            "category": inst["category"],
            "edgar_name": inst["edgar_name"],
            "quarter": quarter.label,
            "filed": any(f["period"] == period for f in filings),
            # Filed, but no holdings: withheld (confidential treatment) or missing.
            "disclosed": disclosed,
            # Missing, not withheld: the cover page reports holdings that the
            # information table does not contain. See _table_missing.
            "table_missing": not disclosed
            and any(f["table_missing"] for f in filings if f["period"] == period),
            "compared": bool(changes),
            "headline": {
                "positions": sum(1 for h in holdings if _is_stock(h)),
                "total_value_usd": sum(h["value_usd"] for h in holdings if _is_stock(h)),
                **{s: status_counts.get(s, 0) for s in STOCK_STATUSES},
                "split_adjusted": sum(1 for c in stock_changes if c["split_flag"]),
                "corporate_actions": sum(1 for c in stock_changes if c["corp_action"]),
                "net_flow_usd": sum(c["est_flow_usd"] or 0 for c in stock_changes),
            },
            "changes": [self._change_json(c) for c in changes],
            "sector_weights": self._sector_weights(cik, prev_period, period),
            "filings": filings,
        }

    def _change_json(self, c: sqlite3.Row) -> JSON:
        sec = self.securities[c["cusip"]]
        return {
            **self._security_json(sec, c["issuer"]),
            "share_type": c["share_type"],
            "put_call": c["put_call"] or None,
            "status": c["status"],
            "split_adjusted": bool(c["split_flag"]),
            "corporate_action": c["corp_action"],
            "prev_cusip": c["prev_cusip"],
            "prev_shares": c["prev_shares"],
            "curr_shares": c["curr_shares"],
            "prev_value_usd": c["prev_value_usd"],
            "curr_value_usd": c["curr_value_usd"],
            "pct_change": _round(c["pct_change"]),
            "est_flow_usd": c["est_flow_usd"],
        }

    def _sector_weights(self, cik: int, prev_period: str, period: str) -> list[JSON]:
        def weights(p: str) -> dict[str, float]:
            totals: dict[str, int] = defaultdict(int)
            for h in self.conn.execute(
                "SELECT cusip, value_usd FROM holdings WHERE cik = ? AND period = ? "
                "AND share_type = 'SH' AND put_call = ''",
                (cik, p),
            ):
                totals[self.securities[h["cusip"]].sector] += h["value_usd"]
            grand = sum(totals.values())
            return {s: v / grand for s, v in totals.items()} if grand else {}

        prev, curr = weights(prev_period), weights(period)
        rows = [
            {
                "sector": s,
                "prev_weight": _round(prev.get(s, 0.0)),
                "curr_weight": _round(curr.get(s, 0.0)),
                "change": _round(curr.get(s, 0.0) - prev.get(s, 0.0)),
            }
            for s in sorted(set(prev) | set(curr))
        ]
        return sorted(rows, key=lambda r: (-(r["curr_weight"] or 0), r["sector"]))

    def stocks(self, quarter: Quarter) -> dict[str, JSON]:
        period = quarter.period.isoformat()
        out: dict[str, JSON] = {}
        for c in self._changes(period):
            if not _is_stock(c):
                continue
            sec = self.securities[c["cusip"]]
            inst = self.institutions[c["cik"]]
            page = out.setdefault(
                sec.key,
                {**self._security_json(sec, c["issuer"]), "quarter": quarter.label, "holders": []},
            )
            page["holders"].append(
                {
                    "cik": c["cik"],
                    "institution": inst["label"],
                    "category": inst["category"],
                    "status": c["status"],
                    "split_adjusted": bool(c["split_flag"]),
                    "corporate_action": c["corp_action"],
                    "prev_shares": c["prev_shares"],
                    "curr_shares": c["curr_shares"],
                    "curr_value_usd": c["curr_value_usd"],
                    "pct_change": _round(c["pct_change"]),
                    "est_flow_usd": c["est_flow_usd"],
                }
            )
        for page in out.values():
            holders = page["holders"]
            holders.sort(key=lambda h: (-h["curr_value_usd"], h["cik"]))
            page["totals"] = {
                "holders": sum(1 for h in holders if h["curr_shares"] > 0),
                "buyers": sum(1 for h in holders if _is_buy(h)),
                "sellers": sum(1 for h in holders if _is_sell(h)),
                "net_flow_usd": sum(h["est_flow_usd"] or 0 for h in holders),
                "total_value_usd": sum(h["curr_value_usd"] for h in holders),
            }
        return out

    def summaries(self, quarter: Quarter) -> JSON:
        period = quarter.period.isoformat()
        quarter_summary: JSON | None = None
        institutions: dict[str, JSON] = {}
        for s in self.conn.execute(
            "SELECT * FROM summaries WHERE period = ? ORDER BY scope, key", (period,)
        ):
            item = {"text": s["text"], "model": s["model"], "created_at": s["created_at"]}
            if s["scope"] == "quarter":
                quarter_summary = item
            else:
                institutions[s["key"]] = item
        return {
            "quarter": quarter.label,
            "author": "Written by Claude",
            "quarter_summary": quarter_summary,
            "institutions": institutions,
        }

    # -- writing ------------------------------------------------------------

    def write(self, out_dir: Path, generated_at: str) -> list[Path]:
        """Write every file to a fresh staging folder, then swap it in.

        A failed export leaves the previous export untouched.
        """
        staging = out_dir.with_name(out_dir.name + ".staging")
        if staging.exists():
            shutil.rmtree(staging)
        written: list[Path] = []

        def put(rel: str, data: object) -> None:
            write_json(staging / rel, data)
            written.append(Path(rel))

        shown = self.quarters
        for q in shown:
            base = q.label
            rollup = self.stock_rollup(q)
            put(f"{base}/overview.json", self.overview(q))
            put(f"{base}/top_adds.json", self.top_adds(rollup, q))
            put(f"{base}/top_exits.json", self.top_exits(rollup, q))
            put(
                f"{base}/filings_feed.json",
                {
                    "quarter": q.label,
                    "filings": [
                        self._filing_json(f, self.institutions.get(f["cik"]))
                        for f in self._filings(q.period.isoformat())
                    ],
                },
            )
            put(f"{base}/summaries.json", self.summaries(q))
            ciks = sorted(
                {f["cik"] for f in self._filings(q.period.isoformat())} & set(self.institutions)
            )
            institutions = [self.institution(cik, q) for cik in ciks]
            for page in institutions:
                put(f"{base}/institutions/{page['cik']}.json", page)
            put(f"{base}/institutions_index.json", institutions_index(institutions, q))
            stocks = self.stocks(q)
            for key, page in sorted(stocks.items()):
                put(f"{base}/stocks/{key}.json", page)
            put(f"{base}/stocks_index.json", stocks_index(stocks, q))

        put(
            "meta.json",
            {
                "data_version": DATA_VERSION,
                "generated_at": generated_at,
                # The default quarter: the newest whose filing deadline has passed.
                "latest_quarter": next(
                    (q.label for q in reversed(shown) if q != self.in_progress), None
                ),
                # Ended, but filings are still arriving (shown with "N of M filed").
                "in_progress_quarter": self.in_progress.label if self.in_progress else None,
                "quarters": [q.label for q in shown],
                "institutions_tracked": len(self.institutions),
                "institutions": [
                    {"cik": cik, "label": r["label"], "category": r["category"]}
                    for cik, r in sorted(self.institutions.items())
                ],
            },
        )
        if out_dir.exists():
            old = out_dir.with_name(out_dir.name + ".old")
            if old.exists():
                shutil.rmtree(old)
            out_dir.rename(old)
            staging.rename(out_dir)
            shutil.rmtree(old)
        else:
            staging.rename(out_dir)
        return written


def institutions_index(pages: Iterable[JSON], quarter: Quarter) -> JSON:
    """One row per institution that filed for the quarter: its headline numbers."""
    rows = []
    for page in pages:
        filed = [f for f in page["filings"] if f["quarter"] == quarter.label]
        rows.append(
            {
                "cik": page["cik"],
                "label": page["label"],
                "category": page["category"],
                "disclosed": page["disclosed"],
                "compared": page["compared"],
                "table_missing": page["table_missing"],
                "last_filed_date": max(f["filed_date"] for f in filed) if filed else None,
                "headline": page["headline"],
            }
        )
    rows.sort(key=lambda r: (-r["headline"]["total_value_usd"], r["cik"]))
    return {"quarter": quarter.label, "institutions": rows}


def stocks_index(pages: Mapping[str, JSON], quarter: Quarter) -> JSON:
    """Every stock page for the quarter with its totals, for lists and search."""
    rows = [
        {
            "key": page["key"],
            "ticker": page["ticker"],
            "cusip": page["cusip"],
            "name": page["name"],
            "sector": page["sector"],
            **page["totals"],
        }
        for page in pages.values()
    ]
    rows.sort(key=lambda r: (-r["total_value_usd"], r["key"]))
    return {"quarter": quarter.label, "stocks": rows}


# Rows are sqlite3.Row (database) or dicts (exported holders); both index by name.
RowLike = sqlite3.Row | Mapping[str, Any]


def _is_stock(row: RowLike) -> bool:
    return bool(row["share_type"] == "SH" and not row["put_call"])


def _excluded(row: RowLike) -> bool:
    """Split-adjusted rows and likely acquisitions or spin-offs are not trades."""
    keys = row.keys()
    split = row["split_flag"] if "split_flag" in keys else row["split_adjusted"]
    action = row["corp_action"] if "corp_action" in keys else row["corporate_action"]
    return bool(split) or action in {"acquisition", "spin_off"}


def _is_buy(row: RowLike) -> bool:
    return not _excluded(row) and row["status"] in {"new", "increased"}


def _is_sell(row: RowLike) -> bool:
    return not _excluded(row) and row["status"] in {"decreased", "exited"}


def export(
    conn: sqlite3.Connection,
    quarters: Iterable[Quarter],
    out_dir: Path,
    generated_at: str,
    in_progress: Quarter | None = None,
) -> list[Path]:
    """Write exports for the display quarters (the baseline quarter gets no folder)."""
    return Exporter(conn, list(quarters), in_progress).write(out_dir, generated_at)
