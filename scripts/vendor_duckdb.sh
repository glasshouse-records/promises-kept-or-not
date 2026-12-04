#!/usr/bin/env bash
# Rebuild src/glasshouse/vendor/duckdb-browser.mjs: DuckDB-WASM's browser module
# with apache-arrow bundled in, so the public explorer loads no code from a CDN.
#
# Why: the explorer used to import DuckDB from cdn.jsdelivr.net at runtime. A
# compromised or hijacked CDN (polyfill.io, 2024) could then rewrite what every
# visitor sees: a false data point shown under our name. Now every byte of code
# the page runs is served from our own Pages site and is pinned:
#   - this bundle is committed, built from npm tarballs whose sha512 must match
#     the pins below (npm's own lockfile integrity, checked here);
#   - the worker + .wasm files are extracted at explorer build time from the
#     DuckDB tarball, verified against explorer.DUCKDB_WASM_SHA512.
# Run after changing DUCKDB_WASM_VERSION in src/glasshouse/explorer.py.
set -euo pipefail

export DUCKDB=1.29.0
export DUCKDB_SHA512="sha512-8Zq7vafQuIz9gklC/9375KE38UlkaS2n8+yvG+/JK7irm3DjwYNJHL4xfplIj0bSHFIg6we5XhWYFqtE/vO3+Q=="
export ARROW=17.0.0
export ARROW_SHA512="sha512-X0p7auzdnGuhYMVKYINdQssS4EcKec9TCXyez/qtJt32DrIMGbzqiaMiQ0X6fQlQpw8Fl0Qygcv4dfRAr5Gu9Q=="
export ESBUILD=0.28.2

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
OUT="$ROOT/src/glasshouse/vendor"
mkdir -p "$OUT"

docker run --rm --platform linux/amd64 -v "$OUT":/out \
  -e DUCKDB -e DUCKDB_SHA512 -e ARROW -e ARROW_SHA512 -e ESBUILD \
  node:22-slim sh -euc '
    mkdir /w && cd /w && npm init -y >/dev/null
    npm install --ignore-scripts --no-audit --no-fund --silent \
      "@duckdb/duckdb-wasm@$DUCKDB" "apache-arrow@$ARROW" "esbuild@$ESBUILD"
    node -e "
      const l = require(\"./package-lock.json\").packages;
      const want = {\"node_modules/@duckdb/duckdb-wasm\": [process.env.DUCKDB, process.env.DUCKDB_SHA512],
                    \"node_modules/apache-arrow\": [process.env.ARROW, process.env.ARROW_SHA512]};
      for (const [k, [v, h]] of Object.entries(want)) {
        if (l[k].version !== v || l[k].integrity !== h) { console.error(\"PIN MISMATCH\", k, l[k]); process.exit(1); }
      }"
    echo "export * from \"@duckdb/duckdb-wasm\";" > entry.mjs
    ./node_modules/.bin/esbuild entry.mjs --bundle --format=esm --platform=browser \
      --target=es2020 --minify --legal-comments=eof --outfile=/out/duckdb-browser.mjs
  '
shasum -a 256 "$OUT/duckdb-browser.mjs"
