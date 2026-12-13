import { describe, expect, it } from "vitest";

import { SizedLru } from "../src/lib/lru";

describe("SizedLru", () => {
  it("never holds more than its size limit", () => {
    const lru = new SizedLru<string>(100);
    for (let i = 0; i < 50; i++) {
      lru.set(`k${i}`, "v", 30);
      expect(lru.totalCost).toBeLessThanOrEqual(100);
    }
    expect(lru.size).toBe(3);
  });

  it("drops the least recently used entry first", () => {
    const lru = new SizedLru<number>(30);
    lru.set("a", 1, 10);
    lru.set("b", 2, 10);
    lru.set("c", 3, 10);
    expect(lru.get("a")).toBe(1); // a is now the most recent
    lru.set("d", 4, 10);
    expect(lru.get("b")).toBeUndefined();
    expect([lru.get("a"), lru.get("c"), lru.get("d")]).toEqual([1, 3, 4]);
  });

  it("does not cache an entry larger than the whole limit", () => {
    const lru = new SizedLru<string>(10);
    lru.set("small", "s", 5);
    expect(lru.set("huge", "h", 11)).toBe(false);
    expect(lru.get("huge")).toBeUndefined();
    expect(lru.get("small")).toBe("s"); // nothing was evicted for it
  });

  it("replaces an entry without counting it twice", () => {
    const lru = new SizedLru<string>(10);
    lru.set("a", "1", 6);
    lru.set("a", "2", 6);
    expect(lru.totalCost).toBe(6);
    expect(lru.get("a")).toBe("2");
  });

  it("rejects a non-positive limit", () => {
    expect(() => new SizedLru(0)).toThrow(RangeError);
  });
});
