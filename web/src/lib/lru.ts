/**
 * A least-recently-used cache with a total size limit.
 *
 * Each entry carries a cost (here: an estimate of the memory a parsed JSON
 * file takes). When the total cost would pass `maxCost`, the least recently
 * used entries are dropped. An entry that costs more than `maxCost` on its own
 * is not cached at all, so the total never exceeds the limit.
 */
export class SizedLru<V> {
  readonly maxCost: number;
  #entries = new Map<string, { value: V; cost: number }>();
  #total = 0;

  constructor(maxCost: number) {
    if (!(maxCost > 0)) throw new RangeError("maxCost must be positive");
    this.maxCost = maxCost;
  }

  get totalCost(): number {
    return this.#total;
  }

  get size(): number {
    return this.#entries.size;
  }

  get(key: string): V | undefined {
    const entry = this.#entries.get(key);
    if (entry === undefined) return undefined;
    // Map keeps insertion order: re-inserting marks the entry most recent.
    this.#entries.delete(key);
    this.#entries.set(key, entry);
    return entry.value;
  }

  set(key: string, value: V, cost: number): boolean {
    this.delete(key);
    if (cost > this.maxCost) return false;
    while (this.#total + cost > this.maxCost) {
      const oldest = this.#entries.keys().next();
      if (oldest.done) break;
      this.delete(oldest.value);
    }
    this.#entries.set(key, { value, cost });
    this.#total += cost;
    return true;
  }

  delete(key: string): void {
    const entry = this.#entries.get(key);
    if (entry === undefined) return;
    this.#entries.delete(key);
    this.#total -= entry.cost;
  }

  clear(): void {
    this.#entries.clear();
    this.#total = 0;
  }
}
