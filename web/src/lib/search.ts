/** Search entries and ranking, shared by the /search.json endpoint and the browser. */

export interface SearchEntry {
  /** What is shown, e.g. "NVDA" or "CalPERS". */
  label: string;
  /** Second line, e.g. "NVIDIA Corp" or "Public pension". */
  sub: string;
  href: string;
  kind: "stock" | "institution";
  /** Ordering among equal matches: larger first (holders, or portfolio value). */
  weight: number;
}

function norm(text: string): string {
  return text
    .normalize("NFKD")
    .replace(/[\u0300-\u036f]/g, "")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, " ")
    .trim();
}

/**
 * Score: exact ticker 0, ticker prefix 1, a word of the name starts with the
 * query 2, the name contains it 3 (queries of 3 or more characters only, so
 * "nv" does not match "iNVestment"). No match: null.
 */
function score(entry: SearchEntry, q: string): number | null {
  const label = norm(entry.label);
  const sub = norm(entry.sub);
  if (entry.kind === "stock") {
    if (label === q) return 0;
    if (label.startsWith(q)) return 1;
  }
  const words = entry.kind === "stock" ? sub : `${label} ${sub}`;
  if (words.split(" ").some((w) => w.startsWith(q)) || label.startsWith(q)) return 2;
  if (q.length >= 3 && (words.includes(q) || label.includes(q))) return 3;
  return null;
}

export function search(entries: SearchEntry[], query: string, limit = 8): SearchEntry[] {
  const q = norm(query);
  if (!q) return [];
  const hits: { entry: SearchEntry; score: number }[] = [];
  for (const entry of entries) {
    const s = score(entry, q);
    if (s !== null) hits.push({ entry, score: s });
  }
  hits.sort((a, b) => a.score - b.score || b.entry.weight - a.entry.weight);
  return hits.slice(0, limit).map((h) => h.entry);
}
