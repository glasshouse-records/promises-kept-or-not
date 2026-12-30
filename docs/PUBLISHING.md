# Publishing Glasshouse

This is the runbook for making the dataset public and citable. **Nothing here
runs automatically** — every step is a deliberate, authenticated action you take.
The agent prepares everything *up to* these steps; it cannot (and must not) push,
authenticate, or publish on your behalf.

There are two independent things you can publish:

1. **The dataset** → a versioned bundle with a **DOI** (the citable artifact for
   researchers). This is the point of the project.
2. **The code** → the public GitHub repository (optional, supports
   reproducibility and "honest access").

You can do either, both, or neither. The dataset DOI is the high-value one.

---

## 0. Pre-flight (do this first)

```sh
# Rebuild a fresh, verified bundle from the current ledger, with exactly the locked packages:
scripts/release_env.sh
.venv-release/bin/glasshouse release --version "$(date +%F)"

# Verify it end-to-end (must print no failures):
cd data/releases/v$(date +%F) && sha256sum -c MANIFEST.sha256 && cd -

# Sanity-check what's inside (coverage is stated honestly here):
cat data/releases/v$(date +%F)/DATASHEET.md
```

Edit [`.zenodo.json`](../.zenodo.json): `version`, and the paragraph on errors once a corrected version is out. The creator stays
"Glasshouse": no personal name, ORCID or affiliation. Zenodo also shows the name of the uploading
account, so check the account's public profile first.

Before the first corrected version: `python scripts/correct_ledger.py`, read what it reports, then
the same with `--use`, with no other program using the ledger. It works on a copy and swaps the
copy in only if every check passes.
It needs about 27 GB of free disk space and says so if there is less; the old ledger is kept beside the new one.
Then `glasshouse ingest enforcement --source all`: enforcement rows without a working link to their case are
not published, and rows read before December 2026 have none.

---

## 1. Publish the dataset to Zenodo (gets a DOI)

Zenodo (https://zenodo.org, free, run by CERN) mints a permanent DOI and stores
up to 50 GB per record. This is the canonical path for a citable dataset.

**Manual deposit (recommended — gives the *data* a DOI, not just the code):**

1. Sign in to https://zenodo.org → **New upload**.
2. Upload the files from `data/releases/v<DATE>/` — at minimum:
   `facts/*.parquet`, `facts/*.csv[.gz]`, `datapackage.json`, `DATASHEET.md`,
   `COVERAGE.json`, `MANIFEST.sha256`, `README.md`.
   Zip the directory first, in `data/releases`, exactly like this:
   `TZ=UTC zip -qrX glasshouse-v<DATE>.zip v<DATE> -x '*.DS_Store'`. Without `TZ=UTC` and `-X` the zip
   states the time zone and user number of your computer. Upload it with MANIFEST.sha256 beside it.
3. Metadata: **Upload type** = Dataset, **License** = CC-BY-4.0. Copy the
   title/description/keywords from `.zenodo.json`. A new version takes over the text of the one before,
   and since 2026-12-28 that text says "Withdrawn. Do not use this version": replace it.
4. Under **Visibility**, set the files to **Public**: the versions before the first corrected one are
   restricted, and a new version may take that over. Then **Publish.** Zenodo issues a DOI immediately. Use the *concept DOI* (the
   "all versions" one) when you cite — later releases become new versions under it.
5. Put the DOI in `README.md` (the "Cite it" section) and in future releases'
   `README.md` template (`src/glasshouse/release.py:_readme`).
6. Add the version and the sha256 of its `MANIFEST.sha256` to `config/published_releases.yaml`.
   From then on that version cannot be rebuilt here, and the explorer shows its DOI only beside
   exactly these files.

---

## 2. The code repository

It is public at github.com/glasshouse-records/promises-kept-or-not. Before any push, once per
clone, and again after every change of it: `python3 scripts/push_guard.py install`. It refuses a push that would reveal who runs this.

If you want each tagged release archived to Zenodo automatically:

1. Enable the repo at https://zenodo.org/account/settings/github/ (flip the
   switch for `glasshouse`).
2. Cut a GitHub release — Zenodo archives the **source** and mints a DOI for it:
   ```sh
   gh release create v$(date +%F) --title "Glasshouse v$(date +%F)" \
     --notes "Dataset + code snapshot. See DATASHEET.md for coverage."
   ```
   Note: the GitHub-Zenodo integration archives the *repo* (code), not the
   gitignored data bundle (several gigabytes). For the **data** DOI, use the manual Zenodo
   deposit in step 1. You can also attach bundle files to the GitHub release:
   ```sh
   gh release upload v$(date +%F) data/releases/v$(date +%F)/facts/votes.parquet
   ```

---

## What stays private regardless

- Withdrawn enforcement rows and every source outside the two official lists.
- Lines of the 2022-23 text filings that two parsers did not both read the same way.
- Policy documents (copyright): only dates, links and hashes are published.
- Stories, drafts and everything in `data/desk/`.

These boundaries are enforced in code (`publish.PUBLIC_TABLES`, `PUBLISHABLE_ENFORCEMENT_SQL`) and pinned by
tests (`tests/test_release.py`, `tests/test_publish.py`) — not left to this
checklist.

## Each time you publish a new version

1. `.venv-release/bin/glasshouse release --version <DATE>` → fresh bundle.
2. `sha256sum -c MANIFEST.sha256` → verify.
3. New Zenodo version under the same concept DOI (and/or a new GitHub release).
4. Update the DOI/date references if needed.
5. Record the manifest's hash (section 1, step 6), then refresh the browser explorer (GitHub Pages, `gh-pages` branch, live at
   https://glasshouse-records.github.io/promises-kept-or-not/) once
   `CITATION.cff` carries the new DOI and version (the page reads them from there; the
   build refuses a dated release that `CITATION.cff` does not name):
   `PYTHONPATH=src .venv/bin/python -m glasshouse.explorer --release data/releases/v<DATE> --out data/_site/explore`
   (`--draft` to look at a version before it is published; the page then says so),
   check it in a browser, then run `sh scripts/commit_page.sh`. (The page was unpublished on 2026-12-26;
   pushing `gh-pages` puts it online again, so push only a corrected version.) It makes the single commit of the
   local branch `gh-pages`, without your name or time zone, and prints the push command for you.
   Never make a git repository inside `data/_site/explore`: it would bypass the push guard.
   The build downloads DuckDB-WASM's npm tarball once (cached in `data/cache/vendor/`)
   and refuses it unless its sha512 matches the pin in `explorer.py`. The page loads
   no code from anywhere else. To change the DuckDB version, update the pins and run
   `scripts/vendor_duckdb.sh`.
