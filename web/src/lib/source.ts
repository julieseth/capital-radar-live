/**
 * Where the exported JSON comes from.
 *
 * - FolderSource: a plain exports folder (local development, tests, CI).
 * - ReleaseSource: the pipeline's bucket layout, read from Cloud Storage in
 *   production (or from a local folder in that layout, in tests):
 *
 *       current.json          the live release and the pipeline's run log
 *       releases/<id>.json    manifest: export path -> object hash
 *       objects/<sha256>.json file contents, never changed once written
 *
 *   The pipeline switches current.json only after a release is complete, so
 *   the site always serves one whole release. Objects never change, so they
 *   are cached by hash and the cache never needs emptying.
 */
import { readFile } from "node:fs/promises";
import path from "node:path";

import type { PipelineStatus } from "./types";

export interface SourceState {
  /** Changes whenever the data changes. */
  version: string;
  /** The pipeline's run log; null when the data is not from the pipeline's bucket. */
  status: PipelineStatus | null;
}

export interface Source {
  /** Cached files are keyed by content, so they never go stale. */
  readonly immutableKeys: boolean;
  refresh(): Promise<SourceState>;
  /** Cache key for an export path, or null when the current data has no such file. */
  keyFor(rel: string): string | null;
  read(key: string): Promise<string | null>;
}

async function readText(file: string): Promise<string | null> {
  try {
    return await readFile(file, "utf8");
  } catch (err) {
    if ((err as NodeJS.ErrnoException).code === "ENOENT") return null;
    throw err;
  }
}

export class FolderSource implements Source {
  readonly immutableKeys = false;
  readonly dir: string;

  constructor(dir: string) {
    this.dir = path.resolve(dir);
  }

  async refresh(): Promise<SourceState> {
    const text = await readText(path.join(this.dir, "meta.json"));
    if (text === null) throw new Error(`no meta.json in ${this.dir}`);
    const meta = JSON.parse(text) as { generated_at: string };
    return { version: meta.generated_at, status: null };
  }

  keyFor(rel: string): string {
    return rel;
  }

  read(key: string): Promise<string | null> {
    return readText(path.join(this.dir, key));
  }
}

/** Reads one object of the bucket by name: null when it does not exist. */
export type ObjectReader = (name: string) => Promise<string | null>;

const HASH = /^[0-9a-f]{64}$/;

interface Current extends PipelineStatus {
  release: string;
  manifest: string;
}

export class ReleaseSource implements Source {
  readonly immutableKeys = true;
  #read: ObjectReader;
  #release: string | null = null;
  #files = new Map<string, string>();

  constructor(read: ObjectReader) {
    this.#read = read;
  }

  async refresh(): Promise<SourceState> {
    const text = await this.#read("current.json");
    if (text === null) throw new Error("current.json not found: no release published yet");
    const current = JSON.parse(text) as Current;
    if (!current.release || !current.manifest) throw new Error("current.json names no release");
    if (current.release !== this.#release) {
      const manifest = await this.#read(current.manifest);
      if (manifest === null) throw new Error(`${current.manifest} not found`);
      const files = (JSON.parse(manifest) as { files: Record<string, string> }).files;
      this.#files = new Map(Object.entries(files).filter(([, sha]) => HASH.test(sha)));
      this.#release = current.release;
    }
    return {
      version: current.release,
      status: {
        release: current.release,
        generated_at: current.generated_at,
        checked_at: current.checked_at ?? null,
        runs: Array.isArray(current.runs) ? current.runs : [],
      },
    };
  }

  keyFor(rel: string): string | null {
    return this.#files.get(rel) ?? null;
  }

  read(key: string): Promise<string | null> {
    if (!HASH.test(key)) return Promise.resolve(null);
    return this.#read(`objects/${key}.json`);
  }
}

/** A local folder in the bucket layout (tests and local checks). */
export function folderReader(dir: string): ObjectReader {
  const root = path.resolve(dir);
  return (name) => readText(path.join(root, name));
}

const METADATA_TOKEN =
  "http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/token";

/**
 * Cloud Storage through its JSON API, authenticated as the Cloud Run service's
 * own service account (a token from the metadata server; no key files).
 */
export function gcsReader(bucket: string, fetchFn: typeof fetch = fetch): ObjectReader {
  let token: { value: string; expires: number } | null = null;

  async function accessToken(): Promise<string> {
    if (token && Date.now() < token.expires) return token.value;
    const res = await fetchFn(METADATA_TOKEN, { headers: { "Metadata-Flavor": "Google" } });
    if (!res.ok) throw new Error(`metadata server: HTTP ${res.status}`);
    const body = (await res.json()) as { access_token: string; expires_in: number };
    token = { value: body.access_token, expires: Date.now() + (body.expires_in - 60) * 1000 };
    return token.value;
  }

  return async (name) => {
    const url =
      `https://storage.googleapis.com/storage/v1/b/${encodeURIComponent(bucket)}` +
      `/o/${encodeURIComponent(name)}?alt=media`;
    const res = await fetchFn(url, {
      headers: { Authorization: `Bearer ${await accessToken()}` },
      signal: AbortSignal.timeout(10_000),
    });
    if (res.status === 404) return null;
    if (!res.ok) throw new Error(`Cloud Storage ${name}: HTTP ${res.status}`);
    return res.text();
  };
}

/** DATA_BUCKET (gs://name, or a folder in the bucket layout) wins over DATA_DIR. */
export function sourceFromEnv(env: NodeJS.ProcessEnv): Source {
  const bucket = env["DATA_BUCKET"]?.trim();
  if (bucket) {
    if (bucket.startsWith("gs://")) {
      return new ReleaseSource(gcsReader(bucket.slice("gs://".length).replace(/\/+$/, "")));
    }
    return new ReleaseSource(folderReader(bucket));
  }
  return new FolderSource(env["DATA_DIR"] ?? "data");
}
