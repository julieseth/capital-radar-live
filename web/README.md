# web

The Capital Radar Live website: [Astro](https://astro.build) with the Node adapter, rendering every page on request from the JSON that `pipeline/` exports. It never contacts SEC.

## How pages get data

- `src/lib/data.ts` reads files from `DATA_DIR` (default `./data`). Quarters, CIKs and stock keys are checked against strict patterns before any file is opened.
- Parsed files are kept in a size-capped LRU cache (`src/lib/lru.ts`). The cap is `DATA_CACHE_MB` (default 64), and each file is charged twice its size on disk: measured on the real exports, a parsed file takes 0.8 to 1.3 times its size on the V8 heap. In the container the heap is capped at 256 MB (`NODE_OPTIONS`), inside Cloud Run's 512 MiB.
- `meta.json` is re-read at most once a minute. When its `generated_at` changes, the cache is emptied, so new data shows up without a restart (Phase 3 mounts the data bucket at `/data`).
- `src/middleware.ts` redirects `www.capitalradarlive.com` to `capitalradarlive.com`, adds security and cache headers, and gzips pages.

## Pages

| Path                                   | Shows                                                                                                                                                 |
| -------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------- |
| `/`                                    | Dashboard: headline numbers, filing activity, net buying by sector, most-added and most-exited stocks, latest filings                                 |
| `/institutions`, `/institutions/{cik}` | Every tracked institution; one institution's position changes (tabs, paging), sector weights, filing history, CSV export at `/institutions/{cik}.csv` |
| `/stocks`, `/stocks/{key}`             | Every stock (sort, sector filter); one stock's tracked holders                                                                                        |
| `/filings`, `/sectors`                 | 13F filings for a quarter; net flow by sector across quarters                                                                                         |
| `/methodology`, `/how-i-built-this`    | How the numbers are made and their limits; how the project was built                                                                                  |
| `/search.json`                         | Entries for the search box (`/` focuses it)                                                                                                           |

Every page takes `?q=YYYY-Qn` for an earlier quarter, and shows the data's as-of date, "Not investment advice" and a Methodology link.

## Develop

```bash
npm ci
npm run build && DATA_DIR=../pipeline/data/exports npm start   # http://localhost:4321
npm run dev                                                    # live reload; set DATA_DIR too
npm run check          # astro check (TypeScript)
npm run format:check   # prettier
npm test               # vitest; the page tests start dist/ on pipeline/tests/golden
```

CI also runs `npx lhci autorun` (Lighthouse; accessibility must score at least 90) and builds and runs the Docker image.

## Deploy

[`.github/workflows/deploy-web.yml`](../.github/workflows/deploy-web.yml) runs on merges to `main` that touch `web/`. It downloads the data release named in `snapshot.json`, refuses it unless the SHA-256 matches and it holds only JSON, unpacks it into `snapshot/`, builds `Dockerfile`, pushes to Artifact Registry and deploys the `web` Cloud Run service.

To publish new data before Phase 3 automates it:

```bash
cd pipeline && uv run capital-radar run --quarters 5
uv run capital-radar snapshot --out /tmp/exports.tar.gz     # prints the SHA-256
gh release create data-YYYY-MM-DD /tmp/exports.tar.gz --title "Data snapshot YYYY-MM-DD"
# then update web/snapshot.json (release, sha256, bytes, files, generated_at) in a pull request
```
