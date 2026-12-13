# Phase 2 plan: website, first live release

Status: approved by the owner on 2026-12-13, with the recommended answers to decisions 1–3 and two additions:

- **Bounded cache.** The server's in-memory JSON cache is an LRU with a size limit (measured in bytes of source JSON), so the process stays well under the 512 MiB Cloud Run memory limit.
- **Clean snapshot.** `exports.tar.gz` contains only exported JSON: no SEC cache, no `.env`, nothing containing `SEC_USER_AGENT`. A script builds it from the exports folder with a file allow-list (`*.json` only) and refuses to package anything that contains an email address or the user-agent string, and a test covers that check.

## What I found that shapes the plan

- **The exports are too big to commit.** They come to 188 MB in 22,881 files (about 20 MB gzipped), and over 4,500 of them are stock pages for each quarter.
- **Two filings have empty holdings tables.** Norges Bank's 2026-Q1 and Q3 13F-HRs contain only a placeholder row (issuer `NA`, CUSIP `000000000`, value 0), even though their cover pages list about 1,500 positions. The pipeline read them correctly. Norges fixed the same problem for Q3 2025 with a later amendment. NJ Common Pension Fund E's 2026-Q3 filing also has no holdings. Shown as-is, the Norges page would read "0 positions".
- **The mockup and the spec disagree in places,** and I'll follow the spec: left sidebar instead of the top nav, evergreen accent instead of lime, and "Capital Radar Live" instead of "Patient Capital". The mockup's "Ask about this quarter" box is Phase 6, so I'll leave it out.
- **Owner decision:** health insurers such as Centene count as Health Care.

## Three decisions for the owner

1. **Framework: Astro with server rendering, rather than a purely static site (recommended).** The trade-off: the spec says "static website", but pre-building every page means over 22,000 pages, and in Phase 3 it would mean a rebuild and redeploy every time the data changes.
   - My recommendation: a small Node server on Cloud Run reads the exported JSON from disk and renders the HTML for each request, caching the parsed files in memory. Methodology and How I Built This are pre-built as plain pages.
   - Visitors still get ready-made HTML with very little JavaScript, and the site still never contacts SEC.
   - In Phase 3 the data bucket is attached to the same folder, so new data shows up without a redeploy.
   - I chose Astro over Next.js because Next.js sends its React runtime to every page.
2. **Data snapshot as a GitHub Release file instead of a git commit (recommended).** The spec says "committed data snapshot".
   - Instead, I'd upload `exports.tar.gz` (about 20 MB) as a release file and commit only its checksum.
   - The deploy workflow downloads the file, checks the checksum and copies the data into the image. This keeps 23,000 generated files out of git history.
   - The alternative is committing the tarball to git, which adds 20 MB to every clone permanently.
3. **Sidebar links that the spec lists but that come in later phases.** "AI Research" (Phase 4) and "Data Pipeline" (Phase 3) would appear greyed out and marked "Soon". The other sidebar pages all have data now, so they'll be real pages.

## What I'll build (branch `phase-2-website`, one PR)

### Pipeline fixes (with tests, and updated golden files where the output changes)

- Health insurers count as Health Care. SIC code 6324 ("hospital and medical service plans") will map to Health Care ahead of the general Financials range. A test will check this with Centene's SIC code, and I'll re-export the data.
- Each filing in the exports will also carry the number of positions its cover page lists and the number of rows the pipeline actually read. When the cover page says ~1,500 and the table has none, the site will say "Filed with an empty holdings table; waiting for an amendment" instead of showing 0.
- I'll find out why Roivant (G76279101) and SharkNinja (G8068L108) get no ticker from OpenFIGI. If a fix comes out of real OpenFIGI data, I'll apply it. If not, I'll ask, and I won't make up tickers.

### Website (`web/`, Astro and TypeScript)

- **Pages:**
  - Dashboard, with a picker for the reporting period
  - A page for each institution, with Export CSV and View on EDGAR buttons
  - A page for each stock
  - Index pages for Institutions, Stocks and 13F Filings
  - Sector Analysis
  - Methodology: the 13F rules, the known limits, the SIC-based sectors with the health-insurer exception, the stock-for-stock merger caveat, and the empty-table case
  - How I Built This
- **Design:** the spec's colors and font sizes, with Geist and Geist Mono served from the site itself (no Google Fonts). On phones the sidebar becomes a menu.
- **Search box:** searches tickers and institutions, with the "/" shortcut. Its search list loads only when you focus the box.
- **Charts:** inline SVG, each with a text description and a data table.
- **Status tags:** New, Increased, Decreased, Exited and Split adjusted.
- **Headline cards:** they use only fields that exist in `overview.json`: institutions reporting out of 55, new positions, buys and sells, and estimated net flow. No mockup figures that aren't in the data, such as "positions compared".
- **On every page:**
  - the as-of date
  - "Not investment advice"
  - a Methodology link
  - links from numbers to the stock, institution or EDGAR filing they come from
- **No "Sample data" pill,** because the data is real. The status line will say "Snapshot · data as of Dec 13, 2026" rather than "Live", since live syncing starts in Phase 3.
- **No AI briefing card yet:** it only appears once summaries exist (Phase 4). Latest filings takes its place.
- **Redirect and compression:** requests to `www.capitalradarlive.com` get a 301 redirect to `capitalradarlive.com`. Responses are compressed and carry cache headers.
- **Development on the VM:** the site builds here, but slowly. Lighthouse runs in CI.

### CI

- New `web` job:
  - type checks (`astro check`)
  - formatting check
  - unit tests for the number formatting and data loading (Vitest)
  - a test that the pages show the same numbers as a small test copy of the JSON
  - a build
  - Lighthouse CI, which fails if accessibility scores below 90
- All actions pinned to commit SHAs.

### Container and infrastructure

- `web/Dockerfile`: a two-stage build on Node 24 slim, pinned by digest, running as a non-root user.
- Terraform additions:
  - an Artifact Registry repository that keeps only the 3 most recent images
  - a Cloud Run service: no minimum instances, at most 2, 512 MiB, open to the public
  - a `web-runtime` service account with no roles
  - a `web-deployer` service account that can only push images to that repository and deploy that one service, and can be used only by workflow runs on `main` (pull requests can't use it)
  - domain mappings for the main domain and `www` (changed after merge: made by hand with gcloud, because Search Console does not accept a service account as a domain owner)
  - outputs listing the DNS records to add
- Terraform won't touch the container image, so deploys and `apply` don't overwrite each other.
- `.github/workflows/deploy-web.yml`: on each merge to `main` that changes `web/`, plus a manual trigger. It downloads the snapshot, builds and pushes the image, and deploys it.
- README: add the website, the deploy steps and the "Built with Claude Code" section.

## Steps that cost money or need the owner

**A. GCP setup the owner runs in Cloud Shell** (it will go in `infra/bootstrap/phase2.sh`, with the exact commands shown before it is run). It turns on the Cloud Run and Artifact Registry APIs (free in themselves) and gives `terraform-deployer` four roles:

- `roles/run.admin`
- `roles/artifactregistry.admin`
- `roles/iam.serviceAccountAdmin`
- `roles/iam.serviceAccountUser`

**B. Domain ownership check, before merging.** Google only lets a domain be attached to Cloud Run by an account that has proven it owns the domain.

1. Run `gcloud domains verify capitalradarlive.com` in Cloud Shell, which opens Search Console.
2. Add the TXT record it gives you at GoDaddy.
3. ~~In Search Console, add `terraform-deployer` as a verified owner.~~ Not possible: Search Console rejects service accounts ("email not found"). The owner creates the two mappings with gcloud instead; see `infra/bootstrap/README.md`.

**C. Publishing the data snapshot,** with approval: `gh release create data-2026-12-13 exports.tar.gz`. This is public, since the repo is public. It costs nothing.

**D. `terraform apply` in CI (billable).** It runs after the PR is merged, in the `production` environment, and waits for approval. The PR shows the plan first. It creates the Artifact Registry repository, the Cloud Run service, two service accounts and two domain mappings. Expected cost is under $0.10 a month: Cloud Run scales to zero and stays within the free tier at this traffic, and stored images cost about $0.10 per GB a month above the free 0.5 GB. Domain mappings are free.

**E. Repository variable,** with approval: `gh variable set GCP_WEB_DEPLOY_SA` set to the `web-deployer` email.

**F. First deploy (small storage cost):** a manual run of `deploy-web.yml` after D. It pushes about a 300 MB image and creates the first live version of the site.

**G. GoDaddy DNS,** using the values Terraform prints after D (not guessed in advance):

- Delete GoDaddy's default "Parked" A record on `@` and its default `www` CNAME, and turn off domain forwarding if it's on.
- Add the 4 A and 4 AAAA records for `@` from the Terraform output.
- Add a `www` CNAME pointing to `ghs.googlehosted.com`.
- If any CAA records exist, add one that allows `pki.goog`.
- Domain privacy doesn't affect any of this.
- Google then issues the HTTPS certificate, which takes 15–60 minutes.

## How "Done when" will be checked

- **Every page over HTTPS:** `curl -I` on each page type at `https://capitalradarlive.com`, plus a check that `www` returns a 301.
- **Numbers match the JSON:** the CI test, plus a manual spot check of 5 numbers against the snapshot.
- **Lighthouse accessibility at least 90:** enforced in CI, plus one run against the live site.
