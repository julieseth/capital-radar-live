/** Test helper: the pipeline's bucket layout, built from the golden exports. */
import { createHash } from "node:crypto";
import { mkdirSync, readFileSync, readdirSync, statSync, writeFileSync } from "node:fs";
import path from "node:path";

export const GOLDEN = path.resolve(__dirname, "../../pipeline/tests/golden");

function walk(dir: string, base = dir): string[] {
  return readdirSync(dir).flatMap((name) => {
    const full = path.join(dir, name);
    return statSync(full).isDirectory() ? walk(full, base) : [path.relative(base, full)];
  });
}

/** Writes the golden exports into a folder in the pipeline's bucket layout. */
export function publish(
  bucket: string,
  release: string,
  edit?: (rel: string, text: string) => string,
): void {
  const files: Record<string, string> = {};
  for (const rel of walk(GOLDEN)) {
    let text = readFileSync(path.join(GOLDEN, rel), "utf8");
    if (edit) text = edit(rel, text);
    const sha = createHash("sha256").update(text).digest("hex");
    mkdirSync(path.join(bucket, "objects"), { recursive: true });
    writeFileSync(path.join(bucket, "objects", `${sha}.json`), text);
    files[rel] = sha;
  }
  mkdirSync(path.join(bucket, "releases"), { recursive: true });
  writeFileSync(path.join(bucket, "releases", `${release}.json`), JSON.stringify({ files }));
  writeFileSync(
    path.join(bucket, "current.json"),
    JSON.stringify({
      release,
      manifest: `releases/${release}.json`,
      generated_at: "2026-12-21T11:00:00+00:00",
      checked_at: "2026-12-21T13:00:00+00:00",
      runs: [{ started_at: "2026-12-21T12:59:00+00:00", mode: "intraday", status: "ok" }],
    }),
  );
}
