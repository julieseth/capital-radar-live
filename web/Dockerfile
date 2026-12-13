# Capital Radar Live website. Built and pushed by .github/workflows/deploy-web.yml.
#
# The build context must contain snapshot/, the exported JSON (the workflow
# unpacks the data release there). It is copied to /data, read-only. In Phase 3
# the data bucket is mounted at /data instead.

# node:24-slim, pinned by digest (multi-arch index).
FROM node:24-slim@sha256:115c0283a4266dd3efe6c0cd3841738842d8fd66fb8b4fd2eebbaee2ff7d27b8 AS build
WORKDIR /app
ENV ASTRO_TELEMETRY_DISABLED=1
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY astro.config.mjs tsconfig.json ./
COPY public ./public
COPY src ./src
RUN npm run build && npm prune --omit=dev --no-audit --no-fund

FROM node:24-slim@sha256:115c0283a4266dd3efe6c0cd3841738842d8fd66fb8b4fd2eebbaee2ff7d27b8
WORKDIR /app
# Cloud Run gives the container 512 MiB. The V8 heap is capped at 256 MB, and
# the JSON cache at 64 MB of that (src/lib/data.ts), so memory stays well under.
ENV NODE_ENV=production \
    HOST=0.0.0.0 \
    PORT=8080 \
    DATA_DIR=/data \
    DATA_CACHE_MB=64 \
    NODE_OPTIONS=--max-old-space-size=256
COPY --from=build /app/package.json ./
COPY --from=build /app/node_modules ./node_modules
COPY --from=build /app/dist ./dist
COPY snapshot/ /data/
USER node
EXPOSE 8080
CMD ["node", "dist/server/entry.mjs"]
