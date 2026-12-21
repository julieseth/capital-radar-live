/**
 * End-to-end in bucket mode: the built server reads a release from a folder in
 * the pipeline's bucket layout, with Q3 2026 marked in progress.
 */
import { spawn, type ChildProcess } from "node:child_process";
import { existsSync, mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { afterAll, beforeAll, describe, expect, it } from "vitest";

import { publish } from "./bucket";

const ENTRY = path.resolve(__dirname, "../dist/server/entry.mjs");
const PORT = 4398;
const BASE = `http://127.0.0.1:${PORT}`;

let server: ChildProcess;

const text = (html: string) =>
  html
    .replace(/<script[\s\S]*?<\/script>/g, " ")
    .replace(/<style[\s\S]*?<\/style>/g, " ")
    .replace(/<[^>]+>/g, " ")
    .replace(/&#39;|&#x27;/g, "'")
    .replace(/&amp;/g, "&")
    .replace(/\s+/g, " ");

beforeAll(async () => {
  if (!existsSync(ENTRY)) throw new Error("dist/ is missing: run `npm run build` first");
  const bucket = mkdtempSync(path.join(tmpdir(), "crl-bucket-"));
  publish(bucket, "r1", (rel, body) =>
    rel === "meta.json"
      ? body
          .replace('"in_progress_quarter":null', '"in_progress_quarter":"2026-Q3"')
          .replace('"latest_quarter":"2026-Q3"', '"latest_quarter":"2026-Q2"')
      : body,
  );
  server = spawn(process.execPath, [ENTRY], {
    env: { ...process.env, DATA_BUCKET: bucket, PORT: String(PORT), HOST: "127.0.0.1" },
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

describe("pages read from the pipeline's bucket", () => {
  it("show that the data is live, with the run log", async () => {
    const home = text(await (await fetch(`${BASE}/`)).text());
    expect(home).toMatch(/Live · checked .+ · data as of Dec 12, 2026, 06:00 UTC/);
    const pipeline = text(await (await fetch(`${BASE}/pipeline`)).text());
    expect(pipeline).toContain("Last checked");
    expect(pipeline).toContain("Intraday check");
  });

  it("label the in-progress quarter, which is not the default", async () => {
    const home = await (await fetch(`${BASE}/`)).text();
    expect(text(home)).toContain("bought in Q2 2026.");
    expect(text(home)).toContain("Q3 2026 vs Q2 2026 (in progress)");
    const q3 = text(await (await fetch(`${BASE}/?q=2026-Q3`)).text());
    expect(q3).toMatch(/Q3 2026 is in progress: \d+ of \d+ institutions have filed so far/);
    expect(q3).toContain("due by Nov 14, 2026");
    const filings = text(await (await fetch(`${BASE}/filings?q=2026-Q3`)).text());
    expect(filings).toContain("Q3 2026 is in progress");
  });
});
