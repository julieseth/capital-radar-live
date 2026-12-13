import type { APIRoute } from "astro";

import { store } from "../lib/data";
import { CATEGORY_LABELS } from "../lib/format";
import type { SearchEntry } from "../lib/search";

let cached: { version: string; body: string } | null = null;

/** Every stock and institution of the latest quarter, for the search box. */
export const GET: APIRoute = async () => {
  const meta = await store.meta();
  if (cached?.version !== meta.generated_at) {
    const q = await store.quarter(null);
    const [stocks, institutions] = await Promise.all([
      store.stocksIndex(q),
      store.institutionsIndex(q),
    ]);
    const values = new Map(
      institutions.institutions.map((i) => [i.cik, i.headline.total_value_usd]),
    );
    const entries: SearchEntry[] = [
      ...meta.institutions.map((i) => ({
        label: i.label,
        sub: CATEGORY_LABELS[i.category],
        href: `/institutions/${i.cik}`,
        kind: "institution" as const,
        weight: values.get(i.cik) ?? 0,
      })),
      ...stocks.stocks.map((s) => ({
        label: s.ticker ?? s.cusip,
        sub: s.name,
        href: `/stocks/${s.key}`,
        kind: "stock" as const,
        weight: s.holders,
      })),
    ];
    cached = { version: meta.generated_at, body: JSON.stringify(entries) };
  }
  return new Response(cached.body, {
    headers: {
      "Content-Type": "application/json; charset=utf-8",
      "Cache-Control": "public, max-age=300",
    },
  });
};
