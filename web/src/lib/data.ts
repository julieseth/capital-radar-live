/**
 * Reads the pipeline's exported JSON from DATA_DIR. The site never contacts SEC.
 *
 * Parsed files are kept in a size-capped LRU cache (DATA_CACHE_MB, default 64).
 * Each entry is charged twice its file size: measured on the real exports, a
 * parsed file takes 0.8 to 1.3 times its size on the V8 heap, so the cache's
 * real footprint stays under its cap. meta.json is re-read at most once a
 * minute; when its generated_at changes (new data), the cache is emptied.
 */
import { readFile } from "node:fs/promises";
import path from "node:path";

import { SizedLru } from "./lru";
import type {
  FilingsFeed,
  Institution,
  InstitutionsIndex,
  Meta,
  Overview,
  RankedStocks,
  Stock,
  StocksIndex,
  Summaries,
} from "./types";

export const COST_PER_BYTE = 2;
const META_TTL_MS = 60_000;
const QUARTER = /^\d{4}-Q[1-4]$/;
const CIK = /^\d{1,10}$/;
const STOCK_KEY = /^[A-Z0-9][A-Z0-9.-]{0,39}$/;

export class NotFound extends Error {}

export class DataStore {
  readonly dir: string;
  readonly cache: SizedLru<unknown>;
  #meta: { value: Meta; readAt: number } | null = null;
  #now: () => number;

  constructor(dir: string, maxCacheBytes: number, now: () => number = Date.now) {
    this.dir = path.resolve(dir);
    this.cache = new SizedLru(maxCacheBytes);
    this.#now = now;
  }

  async #read<T>(rel: string): Promise<T | null> {
    let text: string;
    try {
      text = await readFile(path.join(this.dir, rel), "utf8");
    } catch (err) {
      if ((err as NodeJS.ErrnoException).code === "ENOENT") return null;
      throw err;
    }
    const value = JSON.parse(text) as T;
    this.cache.set(rel, value, Buffer.byteLength(text) * COST_PER_BYTE);
    return value;
  }

  async #cached<T>(rel: string): Promise<T | null> {
    await this.meta(); // drops the cache when the data has changed
    const hit = this.cache.get(rel);
    if (hit !== undefined) return hit as T;
    return this.#read<T>(rel);
  }

  async meta(): Promise<Meta> {
    const now = this.#now();
    if (this.#meta && now - this.#meta.readAt < META_TTL_MS) return this.#meta.value;
    const text = await readFile(path.join(this.dir, "meta.json"), "utf8");
    const value = JSON.parse(text) as Meta;
    if (this.#meta && this.#meta.value.generated_at !== value.generated_at) this.cache.clear();
    this.#meta = { value, readAt: now };
    return value;
  }

  /** The requested quarter if the data has it, otherwise the latest. */
  async quarter(requested: string | null | undefined): Promise<string> {
    const meta = await this.meta();
    if (requested && QUARTER.test(requested) && meta.quarters.includes(requested)) {
      return requested;
    }
    if (!meta.latest_quarter) throw new NotFound("no quarters exported");
    return meta.latest_quarter;
  }

  async #quarterFile<T>(quarter: string, rel: string): Promise<T> {
    if (!QUARTER.test(quarter)) throw new NotFound(quarter);
    const value = await this.#cached<T>(`${quarter}/${rel}`);
    if (value === null) throw new NotFound(`${quarter}/${rel}`);
    return value;
  }

  overview(q: string): Promise<Overview> {
    return this.#quarterFile(q, "overview.json");
  }
  topAdds(q: string): Promise<RankedStocks> {
    return this.#quarterFile(q, "top_adds.json");
  }
  topExits(q: string): Promise<RankedStocks> {
    return this.#quarterFile(q, "top_exits.json");
  }
  filings(q: string): Promise<FilingsFeed> {
    return this.#quarterFile(q, "filings_feed.json");
  }
  summaries(q: string): Promise<Summaries> {
    return this.#quarterFile(q, "summaries.json");
  }
  institutionsIndex(q: string): Promise<InstitutionsIndex> {
    return this.#quarterFile(q, "institutions_index.json");
  }
  stocksIndex(q: string): Promise<StocksIndex> {
    return this.#quarterFile(q, "stocks_index.json");
  }

  /** null when the institution did not file for the quarter. */
  async institution(q: string, cik: string): Promise<Institution | null> {
    if (!CIK.test(cik)) return null;
    try {
      return await this.#quarterFile<Institution>(q, `institutions/${Number(cik)}.json`);
    } catch (err) {
      if (err instanceof NotFound) return null;
      throw err;
    }
  }

  /** null when no tracked institution held or traded the stock that quarter. */
  async stock(q: string, key: string): Promise<Stock | null> {
    if (!STOCK_KEY.test(key)) return null;
    try {
      return await this.#quarterFile<Stock>(q, `stocks/${key}.json`);
    } catch (err) {
      if (err instanceof NotFound) return null;
      throw err;
    }
  }
}

const cacheMb = Number(process.env["DATA_CACHE_MB"] ?? "64");

export const store = new DataStore(
  process.env["DATA_DIR"] ?? "data",
  (Number.isFinite(cacheMb) && cacheMb > 0 ? cacheMb : 64) * 1024 * 1024,
);
