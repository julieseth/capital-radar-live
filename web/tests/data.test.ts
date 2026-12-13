import { mkdtempSync, cpSync, writeFileSync, readFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { describe, expect, it } from "vitest";

import { COST_PER_BYTE, DataStore } from "../src/lib/data";

const GOLDEN = path.resolve(__dirname, "../../pipeline/tests/golden");

describe("DataStore", () => {
  it("reads the exported files and picks the latest quarter by default", async () => {
    const store = new DataStore(GOLDEN, 1 << 20);
    expect(await store.quarter(null)).toBe("2026-Q3");
    expect(await store.quarter("2026-Q2")).toBe("2026-Q2");
    expect(await store.quarter("2019-Q1")).toBe("2026-Q3"); // not in the data
    expect(await store.quarter("../../etc")).toBe("2026-Q3");
    const overview = await store.overview("2026-Q2");
    expect(overview.quarter).toBe("2026-Q2");
  });

  it("refuses keys that could leave the data folder", async () => {
    const store = new DataStore(GOLDEN, 1 << 20);
    expect(await store.stock("2026-Q2", "../meta")).toBeNull();
    expect(await store.stock("2026-Q2", "..")).toBeNull();
    expect(await store.institution("2026-Q2", "900010/../900020")).toBeNull();
    expect(await store.stock("2026-Q2", "AAA")).not.toBeNull();
    expect(await store.institution("2026-Q2", "900010")).not.toBeNull();
    expect(await store.institution("2026-Q3", "900030")).toBeNull(); // did not file
  });

  it("charges the cache twice each file's size and stays under its limit", async () => {
    const limit = 6_000;
    const store = new DataStore(GOLDEN, limit);
    const files = ["overview.json", "top_adds.json", "filings_feed.json", "stocks_index.json"];
    for (const q of ["2026-Q2", "2026-Q3"]) {
      await store.overview(q);
      await store.topAdds(q);
      await store.filings(q);
      await store.stocksIndex(q);
      expect(store.cache.totalCost).toBeLessThanOrEqual(limit);
    }
    const one = readFileSync(path.join(GOLDEN, "2026-Q3", files[0]!));
    const fresh = new DataStore(GOLDEN, 1 << 20);
    await fresh.overview("2026-Q3");
    expect(fresh.cache.totalCost).toBe(one.byteLength * COST_PER_BYTE);
  });

  it("empties the cache when meta.json says the data changed", async () => {
    const dir = mkdtempSync(path.join(tmpdir(), "crl-"));
    cpSync(GOLDEN, dir, { recursive: true });
    let now = 0;
    const store = new DataStore(dir, 1 << 20, () => now);
    expect((await store.overview("2026-Q3")).headline.buys).toBeGreaterThanOrEqual(0);

    const file = path.join(dir, "2026-Q3/overview.json");
    const changed = JSON.parse(readFileSync(file, "utf8"));
    changed.headline.buys = 12345;
    writeFileSync(file, JSON.stringify(changed));
    expect((await store.overview("2026-Q3")).headline.buys).not.toBe(12345); // still cached

    const meta = JSON.parse(readFileSync(path.join(dir, "meta.json"), "utf8"));
    meta.generated_at = "2030-01-01T00:00:00+00:00";
    writeFileSync(path.join(dir, "meta.json"), JSON.stringify(meta));
    now += 61_000; // meta.json is re-read at most once a minute
    expect((await store.overview("2026-Q3")).headline.buys).toBe(12345);
  });
});
