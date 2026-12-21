import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { describe, expect, it } from "vitest";

import { DataStore } from "../src/lib/data";
import { ReleaseSource, folderReader, gcsReader, type ObjectReader } from "../src/lib/source";
import { publish } from "./bucket";

describe("ReleaseSource", () => {
  it("serves the release current.json names, with the run log", async () => {
    const bucket = mkdtempSync(path.join(tmpdir(), "crl-bucket-"));
    publish(bucket, "r1");
    const store = new DataStore(new ReleaseSource(folderReader(bucket)), 1 << 20);
    expect(await store.quarter(null)).toBe("2026-Q3");
    expect((await store.overview("2026-Q2")).quarter).toBe("2026-Q2");
    expect(await store.stock("2026-Q2", "AAA")).not.toBeNull();
    expect(await store.stock("2026-Q2", "NOPE")).toBeNull();
    const status = await store.status();
    expect(status?.release).toBe("r1");
    expect(status?.checked_at).toBe("2026-12-21T13:00:00+00:00");
    expect(status?.runs[0]?.mode).toBe("intraday");
  });

  it("switches to a new release after the next check, and never mixes releases", async () => {
    const bucket = mkdtempSync(path.join(tmpdir(), "crl-bucket-"));
    publish(bucket, "r1");
    let now = 0;
    const store = new DataStore(new ReleaseSource(folderReader(bucket)), 1 << 20, () => now);
    const before = (await store.overview("2026-Q3")).headline.buys;
    publish(bucket, "r2", (rel, text) =>
      rel === "2026-Q3/overview.json" ? text.replace(/"buys":\d+/, '"buys":12345') : text,
    );
    expect((await store.overview("2026-Q3")).headline.buys).toBe(before); // checked < 1 min ago
    now += 61_000;
    expect((await store.overview("2026-Q3")).headline.buys).toBe(12345);
    expect((await store.status())?.release).toBe("r2");
  });

  it("keeps serving the last release when the bucket cannot be reached", async () => {
    const bucket = mkdtempSync(path.join(tmpdir(), "crl-bucket-"));
    publish(bucket, "r1");
    let down = false;
    const local = folderReader(bucket);
    const flaky: ObjectReader = (name) =>
      down && name === "current.json" ? Promise.reject(new Error("unreachable")) : local(name);
    let now = 0;
    const store = new DataStore(new ReleaseSource(flaky), 1 << 20, () => now);
    await store.meta();
    down = true;
    now += 61_000;
    const errors = console.error;
    console.error = () => {};
    try {
      expect((await store.meta()).latest_quarter).toBe("2026-Q3");
    } finally {
      console.error = errors;
    }
  });

  it("refuses manifest entries that are not content hashes", async () => {
    const source = new ReleaseSource(() => Promise.resolve("{}"));
    expect(await source.read("../current")).toBeNull();
  });
});

describe("gcsReader", () => {
  it("reads objects with a metadata-server token, and maps 404 to null", async () => {
    const calls: { url: string; auth: string | null }[] = [];
    const fake = (async (input: string | URL | Request, init?: RequestInit) => {
      const url = String(input);
      const headers = new Headers(init?.headers);
      calls.push({ url, auth: headers.get("Authorization") });
      if (url.startsWith("http://metadata.google.internal/")) {
        expect(headers.get("Metadata-Flavor")).toBe("Google");
        return Response.json({ access_token: "tok", expires_in: 3600 });
      }
      if (url.includes("/o/objects%2Fmissing.json")) return new Response("", { status: 404 });
      return new Response('{"ok":true}');
    }) as typeof fetch;
    const read = gcsReader("my-bucket", fake);
    expect(await read("current.json")).toBe('{"ok":true}');
    expect(await read("objects/missing.json")).toBeNull();
    const storage = calls.filter((c) => c.url.startsWith("https://storage.googleapis.com/"));
    expect(storage[0]?.url).toBe(
      "https://storage.googleapis.com/storage/v1/b/my-bucket/o/current.json?alt=media",
    );
    expect(storage.every((c) => c.auth === "Bearer tok")).toBe(true);
    expect(calls.filter((c) => c.url.startsWith("http://metadata")).length).toBe(1); // reused
  });
});
