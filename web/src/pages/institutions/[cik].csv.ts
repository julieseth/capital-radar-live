import type { APIRoute } from "astro";

import { store } from "../../lib/data";
import { toCsv } from "../../lib/tables";

/** Every position change in one institution's filing for a quarter, as CSV. */
export const GET: APIRoute = async ({ params, url }) => {
  const q = await store.quarter(url.searchParams.get("q"));
  const inst = await store.institution(q, params["cik"] ?? "");
  if (!inst) return new Response("Not found\n", { status: 404 });
  const header = [
    "quarter",
    "cik",
    "institution",
    "ticker",
    "cusip",
    "name",
    "sector",
    "share_type",
    "put_call",
    "status",
    "split_adjusted",
    "corporate_action",
    "prev_shares",
    "curr_shares",
    "prev_value_usd",
    "curr_value_usd",
    "pct_change",
    "est_flow_usd",
  ];
  const rows = inst.changes.map((c) => [
    inst.quarter,
    inst.cik,
    inst.label,
    c.ticker,
    c.cusip,
    c.name,
    c.sector,
    c.share_type,
    c.put_call,
    c.status,
    c.split_adjusted,
    c.corporate_action,
    c.prev_shares,
    c.curr_shares,
    c.prev_value_usd,
    c.curr_value_usd,
    c.pct_change,
    c.est_flow_usd,
  ]);
  return new Response(toCsv(header, rows), {
    headers: {
      "Content-Type": "text/csv; charset=utf-8",
      "Content-Disposition": `attachment; filename="capital-radar-${inst.cik}-${inst.quarter}.csv"`,
    },
  });
};
