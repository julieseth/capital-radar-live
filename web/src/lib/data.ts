/**
 * Reads the pipeline's exported JSON. The site never contacts SEC.
 *
 * The files come from a Source (see source.ts): an exports folder, or the
 * pipeline's releases in Cloud Storage. The source is checked at most once a
 * minute; when the data changes, a folder source's cache is emptied (a release
 * source caches by content hash, so it needs no emptying).
 *
 * Parsed files are kept in a size-capped LRU cache (DATA_CACHE_MB, default 64).
 * Each entry is charged twice its file size: measured on the real exports, a
 * parsed file takes 0.8 to 1.3 times its size on the V8 heap, so the cache's
 * real footprint stays under its cap. If the source cannot be reached, the last
 * data read keeps being served.
 */
import { SizedLru } from "./lru";
import { FolderSource, sourceFromEnv, type Source, type SourceState } from "./source";
import type {
  FilingsFeed,
  Institution,
  InstitutionsIndex,
  Meta,
  Overview,
  PipelineStatus,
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
  readonly source: Source;
  readonly cache: SizedLru<unknown>;
  #state: { value: SourceState; meta: Meta; readAt: number } | null = null;
  #pending: Promise<void> | null = null;
  #now: () => number;

  constructor(source: Source | string, maxCacheBytes: number, now: () => number = Date.now) {
    this.source = typeof source === "string" ? new FolderSource(source) : source;
    this.cache = new SizedLru(maxCacheBytes);
    this.#now = now;
  }

  async #load<T>(rel: string): Promise<T | null> {
    const key = this.source.keyFor(rel);
    if (key === null) return null;
    const hit = this.cache.get(key);
    if (hit !== undefined) return hit as T;
    const text = await this.source.read(key);
    if (text === null) return null;
    const value = JSON.parse(text) as T;
    this.cache.set(key, value, Buffer.byteLength(text) * COST_PER_BYTE);
    return value;
  }

  async #cached<T>(rel: string): Promise<T | null> {
    await this.#fresh();
    return this.#load<T>(rel);
  }

  /** Re-checks the source at most once a minute; one check at a time. */
  async #fresh(): Promise<void> {
    if (this.#state && this.#now() - this.#state.readAt < META_TTL_MS) return;
    this.#pending ??= this.#refresh().finally(() => {
      this.#pending = null;
    });
    await this.#pending;
  }

  async #refresh(): Promise<void> {
    const readAt = this.#now();
    let value: SourceState;
    try {
      value = await this.source.refresh();
    } catch (err) {
      if (!this.#state) throw err;
      // Keep serving the last data read; try again in a minute.
      console.error("data source check failed:", err);
      this.#state = { ...this.#state, readAt };
      return;
    }
    const changed = this.#state?.value.version !== value.version;
    if (changed && this.source.immutableKeys === false) this.cache.clear();
    let meta = this.#state?.meta;
    if (changed || !meta) {
      // Kept here, outside the LRU cache, so it is never evicted.
      const key = this.source.keyFor("meta.json");
      const text = key === null ? null : await this.source.read(key);
      if (text === null) throw new Error("the data has no meta.json");
      meta = JSON.parse(text) as Meta;
    }
    this.#state = { value, meta, readAt };
  }

  async meta(): Promise<Meta> {
    await this.#fresh();
    return this.#state!.meta;
  }

  /** The pipeline's run log, when the data comes from its bucket. */
  async status(): Promise<PipelineStatus | null> {
    await this.#fresh();
    return this.#state!.value.status;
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
  sourceFromEnv(process.env),
  (Number.isFinite(cacheMb) && cacheMb > 0 ? cacheMb : 64) * 1024 * 1024,
);
