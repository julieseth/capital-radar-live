import type { Category, Change, Holder, Status } from "./types";

const MINUS = "−"; // typographic minus sign
const DASH = "–";

function compact(abs: number): string {
  if (abs >= 1e12) return `${(abs / 1e12).toFixed(2)}T`;
  if (abs >= 1e9) return `${(abs / 1e9).toFixed(1)}B`;
  if (abs >= 1e6) return `${(abs / 1e6).toFixed(1)}M`;
  if (abs >= 1e3) return `${(abs / 1e3).toFixed(1)}K`;
  return `${Math.round(abs)}`;
}

/** $1.4B, $612.0M; `signed` adds + or − (flows). */
export function usd(value: number | null | undefined, signed = false): string {
  if (value === null || value === undefined) return DASH;
  const sign = value < 0 ? MINUS : signed && value > 0 ? "+" : "";
  return `${sign}$${compact(Math.abs(value))}`;
}

/** Exact dollars for titles and CSV readers: $1,234,567. */
export function usdExact(value: number): string {
  const sign = value < 0 ? MINUS : "";
  return `${sign}$${Math.abs(value).toLocaleString("en-US")}`;
}

export function shares(value: number | null | undefined): string {
  if (value === null || value === undefined || value === 0) return DASH;
  return compact(value);
}

export function count(value: number): string {
  return value.toLocaleString("en-US");
}

/** +4.7%, −10.6% from a ratio (0.047). */
export function pct(ratio: number | null | undefined, places = 1): string {
  if (ratio === null || ratio === undefined || !Number.isFinite(ratio)) return DASH;
  const v = ratio * 100;
  const sign = v < 0 ? MINUS : v > 0 ? "+" : "";
  return `${sign}${Math.abs(v).toFixed(places)}%`;
}

/** Percentage points of a portfolio, from a ratio difference: +1.8, −0.4. */
export function points(ratio: number): string {
  const v = ratio * 100;
  const sign = v < 0 ? MINUS : v > 0 ? "+" : "";
  return `${sign}${Math.abs(v).toFixed(1)}`;
}

/** "2026-Q3" -> "Q3 2026". */
export function quarterLabel(q: string): string {
  const [year, part] = q.split("-");
  return `${part} ${year}`;
}

export function previousQuarter(q: string): string {
  const [yearText, part] = q.split("-Q");
  const year = Number(yearText);
  const n = Number(part);
  return n === 1 ? `${year - 1}-Q4` : `${year}-Q${n - 1}`;
}

/** Quarter-end date as "Sep 30". */
export function quarterEnd(q: string): string {
  const n = Number(q.split("-Q")[1]);
  return ["Mar 31", "Jun 30", "Sep 30", "Dec 31"][n - 1] ?? q;
}

/** The 13F deadline for a quarter: 45 days after quarter end, as "Feb 14, 2027". */
export function filingDeadline(q: string): string {
  const [yearText, part] = q.split("-Q");
  const n = Number(part);
  const end = new Date(Date.UTC(Number(yearText), n * 3, 0)); // last day of the quarter
  end.setUTCDate(end.getUTCDate() + 45);
  return day(end.toISOString(), true);
}

/** Time since an ISO timestamp, as "just now", "25 min ago", "3 h ago" or "2 days ago". */
export function ago(iso: string, now: number = Date.now()): string {
  const t = new Date(iso).getTime();
  if (Number.isNaN(t)) return iso;
  const minutes = Math.max(0, Math.floor((now - t) / 60_000));
  if (minutes < 2) return "just now";
  if (minutes < 60) return `${minutes} min ago`;
  const hours = Math.floor(minutes / 60);
  if (hours < 48) return `${hours} h ago`;
  return `${Math.floor(hours / 24)} days ago`;
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/** "2026-11-14" -> "Nov 14" (or "Nov 14, 2026" with the year). */
export function day(iso: string, withYear = false): string {
  const [y, m, d] = iso.slice(0, 10).split("-").map(Number);
  const text = `${MONTHS[(m ?? 1) - 1]} ${d}`;
  return withYear ? `${text}, ${y}` : text;
}

/** An ISO timestamp as "Dec 13, 2026, 06:10 UTC". */
export function timestamp(iso: string): string {
  const t = new Date(iso);
  if (Number.isNaN(t.getTime())) return iso;
  const hh = String(t.getUTCHours()).padStart(2, "0");
  const mm = String(t.getUTCMinutes()).padStart(2, "0");
  return `${day(t.toISOString(), true)}, ${hh}:${mm} UTC`;
}

export const CATEGORY_LABELS: Record<Category, string> = {
  sovereign_wealth: "Sovereign wealth",
  public_pension: "Public pension",
  endowment: "Endowment",
  foundation: "Foundation",
};

export const CATEGORY_ORDER: Category[] = [
  "sovereign_wealth",
  "public_pension",
  "endowment",
  "foundation",
];

export type Tag = "new" | "increased" | "decreased" | "exited" | "unchanged" | "split" | "action";

export const TAG_LABELS: Record<Tag, string> = {
  new: "New",
  increased: "Increased",
  decreased: "Decreased",
  exited: "Exited",
  unchanged: "Unchanged",
  split: "Split adjusted",
  action: "Corporate action",
};

/** Split-adjusted rows and acquisitions or spin-offs are not trades. */
export function tagFor(
  row: Pick<Change | Holder, "status" | "split_adjusted" | "corporate_action">,
): Tag {
  if (row.split_adjusted) return "split";
  if (row.corporate_action === "acquisition" || row.corporate_action === "spin_off")
    return "action";
  return row.status as Status;
}

export function initials(text: string): string {
  const clean = text.replace(/[^A-Za-z0-9 ]/g, " ").trim();
  const words = clean.split(/\s+/).filter(Boolean);
  if (words.length >= 2) return `${words[0]![0]}${words[1]![0]}`.toUpperCase();
  return clean.slice(0, 2).toUpperCase();
}

/** "Cusip G76279101" for a security without a ticker. */
export function securityLabel(s: { ticker: string | null; cusip: string }): string {
  return s.ticker ?? s.cusip;
}

export function edgarCompanyUrl(cik: number): string {
  return `https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK=${String(cik).padStart(10, "0")}&type=13F&dateb=&owner=include&count=40`;
}

/** Keep `q` on links only when it is not the latest quarter. */
export function withQuarter(href: string, q: string, latest: string | null): string {
  if (q === latest) return href;
  return `${href}${href.includes("?") ? "&" : "?"}q=${encodeURIComponent(q)}`;
}
