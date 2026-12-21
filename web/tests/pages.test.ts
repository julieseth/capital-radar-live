/**
 * End-to-end: start the built server on the pipeline's golden exports and
 * check that every page shows the numbers in the JSON. Run `npm run build`
 * first (CI does).
 */
import { spawn, type ChildProcess } from "node:child_process";
import { existsSync, readFileSync } from "node:fs";
import { get } from "node:http";
import path from "node:path";
import { afterAll, beforeAll, describe, expect, it } from "vitest";

import { count, day, usd, usdExact } from "../src/lib/format";
import type {
  FilingsFeed,
  Institution,
  Meta,
  Overview,
  RankedStocks,
  Stock,
} from "../src/lib/types";

const ROOT = path.resolve(__dirname, "..");
const GOLDEN = path.resolve(ROOT, "../pipeline/tests/golden");
const ENTRY = path.join(ROOT, "dist/server/entry.mjs");
const PORT = 4399;
const BASE = `http://127.0.0.1:${PORT}`;

const json = <T>(rel: string): T => JSON.parse(readFileSync(path.join(GOLDEN, rel), "utf8")) as T;

/** Page text as a browser would read it: tags dropped, entities decoded, spaces collapsed. */
function text(html: string): string {
  return html
    .replace(/<script[\s\S]*?<\/script>/g, " ")
    .replace(/<style[\s\S]*?<\/style>/g, " ")
    .replace(/<[^>]+>/g, " ")
    .replace(/&amp;/g, "&")
    .replace(/&#39;|&#x27;/g, "'")
    .replace(/&quot;/g, '"')
    .replace(/\s+/g, " ");
}

async function page(url: string): Promise<{ status: number; body: string; text: string }> {
  const res = await fetch(BASE + url, { redirect: "manual" });
  const body = await res.text();
  return { status: res.status, body, text: text(body) };
}

let server: ChildProcess;

beforeAll(async () => {
  if (!existsSync(ENTRY)) throw new Error("dist/ is missing: run `npm run build` first");
  server = spawn(process.execPath, [ENTRY], {
    env: { ...process.env, DATA_DIR: GOLDEN, PORT: String(PORT), HOST: "127.0.0.1" },
    stdio: "ignore",
  });
  for (let i = 0; i < 100; i++) {
    try {
      await fetch(`${BASE}/methodology`);
      return;
    } catch {
      await new Promise((r) => setTimeout(r, 100));
    }
  }
  throw new Error("server did not start");
});

afterAll(() => {
  server?.kill();
});

describe("pages show the numbers in the JSON", () => {
  const meta = json<Meta>("meta.json");

  it("dashboard", async () => {
    const o = json<Overview>("2026-Q3/overview.json");
    const adds = json<RankedStocks>("2026-Q3/top_adds.json");
    const exits = json<RankedStocks>("2026-Q3/top_exits.json");
    const feed = json<FilingsFeed>("2026-Q3/filings_feed.json");
    const { status, text: t } = await page("/");
    expect(status).toBe(200);
    expect(t).toContain(`${o.headline.institutions_filed} / ${o.institutions_tracked}`);
    expect(t).toContain(`${count(o.headline.new_positions)} `);
    expect(t).toContain(`${count(o.headline.buys)} / ${count(o.headline.sells)}`);
    expect(t).toContain(usd(o.headline.net_flow_usd, true));
    for (const s of adds.stocks.slice(0, 10)) {
      expect(t).toContain(`${s.ticker ?? s.cusip} ${s.name}`);
      expect(t).toContain(
        `${s.buyers} +${s.new_positions} new ${s.sellers} ${usd(s.net_flow_usd, true)}`,
      );
    }
    for (const s of exits.stocks.slice(0, 8)) {
      expect(t).toContain(`${s.exits} ${usd(s.net_flow_usd, true)}`);
    }
    for (const f of feed.filings.slice(0, 6)) {
      expect(t).toContain(f.institution!);
      expect(t).toContain(day(f.filed_date));
    }
    for (const s of o.net_flow_by_sector) {
      expect(t).toContain(`${s.sector} ${usd(s.buy_flow_usd, true)} ${usd(s.sell_flow_usd, true)}`);
    }
  });

  it("dashboard for an earlier quarter", async () => {
    const o = json<Overview>("2026-Q2/overview.json");
    const { text: t } = await page("/?q=2026-Q2");
    expect(t).toContain("bought in Q2 2026.");
    expect(t).toContain(usd(o.headline.net_flow_usd, true));
  });

  it("institution page", async () => {
    const inst = json<Institution>("2026-Q3/institutions/900010.json");
    const { status, text: t } = await page("/institutions/900010?tab=all");
    expect(status).toBe(200);
    expect(t).toContain(inst.label);
    expect(t).toContain(`CIK ${inst.cik}`);
    const h = inst.headline;
    expect(t).toContain(`13F portfolio value ${usd(h.total_value_usd)}`);
    expect(t).toContain(`Positions ${count(h.positions)}`);
    for (const [label, n] of [
      ["New", h.new],
      ["Increased", h.increased],
      ["Decreased", h.decreased],
      ["Exited", h.exited],
    ] as const) {
      expect(t).toContain(`${label} ${count(n)}`);
    }
    // Every stock row is listed once under "All positions"; options are left out.
    const stocks = inst.changes.filter((c) => c.share_type === "SH" && !c.put_call);
    for (const c of stocks) expect(t).toContain(`${c.ticker ?? c.cusip} ${c.name}`);
    expect(inst.changes.some((c) => c.put_call)).toBe(true);
  });

  it("institution whose information table is missing", async () => {
    const inst = json<Institution>("2026-Q2/institutions/900040.json");
    const filing = inst.filings.find((f) => f.quarter === "2026-Q2")!;
    const { text: t } = await page("/institutions/900040?q=2026-Q2");
    expect(t).toContain("The holdings table in this filing is empty.");
    expect(t).toContain(usdExact(filing.table_value_total!));
    expect(t).not.toContain("Holdings withheld");
  });

  it("institution that withheld its holdings", async () => {
    const { text: t } = await page("/institutions/900020?q=2026-Q2");
    expect(t).toContain("Holdings withheld.");
    expect(t).not.toContain("holdings table in this filing is empty");
  });

  it("institution that has not filed for the quarter", async () => {
    const { status, text: t } = await page("/institutions/900030");
    expect(status).toBe(200);
    expect(t).toContain("No 13F for Q3 2026.");
  });

  it("CSV export lists every change", async () => {
    const inst = json<Institution>("2026-Q3/institutions/900010.json");
    const res = await fetch(`${BASE}/institutions/900010.csv`);
    expect(res.headers.get("content-type")).toContain("text/csv");
    const lines = (await res.text()).trim().split("\r\n");
    expect(lines).toHaveLength(inst.changes.length + 1);
    expect(lines[0]).toMatch(/^quarter,cik,institution,ticker/);
  });

  it("stock page", async () => {
    const stock = json<Stock>("2026-Q2/stocks/AAA.json");
    const { status, text: t } = await page("/stocks/AAA?q=2026-Q2");
    expect(status).toBe(200);
    expect(t).toContain(`Tracked holders ${stock.totals.holders}`);
    expect(t).toContain(`Buyers ${stock.totals.buyers}`);
    expect(t).toContain(`Sellers ${stock.totals.sellers}`);
    expect(t).toContain(usd(stock.totals.net_flow_usd, true));
    for (const h of stock.holders) expect(t).toContain(h.institution);
    expect(t).toContain("Split adjusted"); // A split 2:1 at the sovereign fund
  });

  it("stock without a ticker is listed by CUSIP", async () => {
    const { status, text: t } = await page("/stocks/CCCCCCCC3?q=2026-Q2");
    expect(status).toBe(200);
    expect(t).toContain("CCCCCCCC3");
  });

  it("list pages", async () => {
    const stocks = await page("/stocks?q=2026-Q2");
    expect(stocks.text).toContain("AAA");
    const insts = await page("/institutions?q=2026-Q2");
    for (const i of meta.institutions) expect(insts.text).toContain(i.label);
    expect(insts.text).toContain("Holdings table empty; waiting for an amendment");
    const filings = await page("/filings?q=2026-Q2");
    const feed = json<FilingsFeed>("2026-Q2/filings_feed.json");
    expect(filings.text).toContain(`${feed.filings.length} for Q2 2026.`);
    const sectors = await page("/sectors");
    expect(sectors.status).toBe(200);
  });

  it("every page shows the as-of date, the advice note and a Methodology link", async () => {
    for (const url of [
      "/",
      "/institutions",
      "/institutions/900010",
      "/stocks",
      "/stocks/AAA",
      "/filings",
      "/sectors",
      "/methodology",
      "/how-i-built-this",
      "/pipeline",
      "/no-such-page",
    ]) {
      const { body, text: t } = await page(url);
      expect(t, url).toContain("Not investment advice");
      expect(t, url).toContain("Dec 12, 2026, 06:00 UTC"); // meta.generated_at
      expect(body, url).toContain('href="/methodology"');
    }
  });

  it("without the pipeline's bucket, the site says it serves a snapshot", async () => {
    const home = await page("/");
    expect(home.text).toContain("Snapshot · data as of Dec 12, 2026, 06:00 UTC");
    const pipeline = await page("/pipeline");
    expect(pipeline.text).toContain("This copy of the site serves a fixed snapshot");
    expect(pipeline.text).toContain("No runs recorded yet.");
  });

  it("unknown things are 404s", async () => {
    expect((await page("/institutions/123")).status).toBe(404);
    expect((await page("/stocks/NOPE")).status).toBe(404);
    expect((await page("/no-such-page")).status).toBe(404);
  });

  it("redirects www and compresses pages", async () => {
    // fetch() may not set Host, so this one request goes through node:http.
    const www = await new Promise<{ status: number; location: string | undefined }>(
      (resolve, reject) => {
        get(
          {
            host: "127.0.0.1",
            port: PORT,
            path: "/stocks?q=2026-Q2",
            headers: { host: "www.capitalradarlive.com" },
          },
          (res) => {
            res.resume();
            resolve({ status: res.statusCode ?? 0, location: res.headers.location });
          },
        ).on("error", reject);
      },
    );
    expect(www.status).toBe(301);
    expect(www.location).toBe("https://capitalradarlive.com/stocks?q=2026-Q2");
    const gz = await fetch(`${BASE}/`, { headers: { "accept-encoding": "gzip" } });
    expect(gz.headers.get("content-encoding")).toBe("gzip");
  });

  it("search index has every institution and stock", async () => {
    const entries = (await (await fetch(`${BASE}/search.json`)).json()) as { href: string }[];
    for (const i of meta.institutions) {
      expect(entries.some((e) => e.href === `/institutions/${i.cik}`)).toBe(true);
    }
    expect(entries.some((e) => e.href === "/stocks/AAA")).toBe(true);
  });
});
