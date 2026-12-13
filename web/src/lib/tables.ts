/** Pure helpers for the tables: tabs, sorting, paging and CSV. Unit-tested. */
import type { Change } from "./types";

export const PAGE_SIZE = 25;

export interface Page<T> {
  rows: T[];
  page: number;
  pages: number;
  total: number;
  from: number;
  to: number;
}

export function paginate<T>(rows: T[], requested: string | null, size = PAGE_SIZE): Page<T> {
  const total = rows.length;
  const pages = Math.max(1, Math.ceil(total / size));
  const n = Number.parseInt(requested ?? "1", 10);
  const page = Number.isFinite(n) ? Math.min(Math.max(n, 1), pages) : 1;
  const start = (page - 1) * size;
  const slice = rows.slice(start, start + size);
  return { rows: slice, page, pages, total, from: total ? start + 1 : 0, to: start + slice.length };
}

export const CHANGE_TABS = ["largest", "new", "increased", "decreased", "exited", "all"] as const;
export type ChangeTab = (typeof CHANGE_TABS)[number];

export function changeTab(value: string | null): ChangeTab {
  return CHANGE_TABS.find((t) => t === value) ?? "largest";
}

export function isStock(c: Pick<Change, "share_type" | "put_call">): boolean {
  return c.share_type === "SH" && !c.put_call;
}

/** Split-adjusted rows and acquisitions or spin-offs are not trades. */
export function isTrade(c: Pick<Change, "split_adjusted" | "corporate_action">): boolean {
  return (
    !c.split_adjusted && c.corporate_action !== "acquisition" && c.corporate_action !== "spin_off"
  );
}

const absFlow = (c: Change) => Math.abs(c.est_flow_usd ?? 0);

/**
 * Stock rows for a tab. "largest": every change that is not unchanged, by size
 * of the estimated flow. Status tabs count real trades only, as the headline
 * numbers do. "all": every stock position, by current value.
 */
export function changesForTab(changes: Change[], tab: ChangeTab): Change[] {
  const stocks = changes.filter(isStock);
  switch (tab) {
    case "largest":
      return stocks
        .filter((c) => c.status !== "unchanged" || !isTrade(c))
        .sort((a, b) => absFlow(b) - absFlow(a) || a.key.localeCompare(b.key));
    case "all":
      return stocks.sort(
        (a, b) => b.curr_value_usd - a.curr_value_usd || a.key.localeCompare(b.key),
      );
    default:
      return stocks
        .filter((c) => c.status === tab && isTrade(c))
        .sort((a, b) => absFlow(b) - absFlow(a) || a.key.localeCompare(b.key));
  }
}

/**
 * "10:1 split" from share counts, or null when the ratio is not clean. Same
 * tolerance as the pipeline's split rule (diff.SPLIT_RATIO_TOLERANCE): 1%.
 */
export function splitRatio(prev: number, curr: number): string | null {
  if (prev <= 0 || curr <= 0) return null;
  const r = curr >= prev ? curr / prev : prev / curr;
  const rounded = Math.round(r);
  if (rounded < 2 || Math.abs(r - rounded) / rounded > 0.01) return null;
  return curr >= prev ? `${rounded}:1 split` : `1:${rounded} reverse split`;
}

function csvCell(value: string | number | boolean | null): string {
  if (value === null) return "";
  const text = String(value);
  // Quote when needed; prefix formula-like text so spreadsheets do not run it.
  const safe = /^[=+\-@\t\r]/.test(text) && typeof value === "string" ? `'${text}` : text;
  return /[",\n\r]/.test(safe) ? `"${safe.replace(/"/g, '""')}"` : safe;
}

export function toCsv(header: string[], rows: (string | number | boolean | null)[][]): string {
  return [header, ...rows].map((r) => r.map(csvCell).join(",")).join("\r\n") + "\r\n";
}
