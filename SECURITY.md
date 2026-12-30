# Security policy

Glasshouse is a public dataset and the code that builds it. This policy covers
the **code, the build and release pipeline, and the integrity of the published
artifacts** — not the factual content of the public filings the dataset records
(for a wrong or questionable data point, see "Data errors" below).

## Reporting a vulnerability

Please report security issues **privately**, not in a public issue or pull
request:

- Use GitHub's private vulnerability reporting: the repository's **Security**
  tab → **Report a vulnerability**
  (<https://github.com/glasshouse-records/promises-kept-or-not/security/advisories/new>).

This opens a private channel with the maintainer; no email address is needed and
nothing is disclosed publicly until a fix is ready. Please do **not** include
secrets, credentials, or personal data in a report.

**In scope:**

- The Python package (`src/glasshouse/`) — ingest, engine, site/export, the
  release bundler, and the browser explorer.
- The CI and release supply chain (`.github/workflows/`, dependency pinning,
  artifact integrity).
- Anything that could let the published data be silently altered, or let a build
  expose operator-internal data (unreviewed name-level leads, queue state) that
  is meant to stay private.

**Out of scope:**

- The factual content of public filings (SEC N-PX, 13-F, enforcement records).
  A disputed data point is a data error, not a vulnerability.
- Missing coverage. The dataset is deliberately partial; gaps are listed in
  [`docs/KNOWN-GAPS.md`](docs/KNOWN-GAPS.md).

## Data errors

A wrong number, a mis-attributed vote, or a mislabelled policy version is handled
in the open: file a report with the **data-error** issue template, and confirmed
errors are recorded in [`docs/CORRECTIONS.md`](docs/CORRECTIONS.md) and corrected
in the next release.

## Verifying a download

Every release is checksummed. After downloading a version from Zenodo, verify the
files against its `MANIFEST.sha256`. The `DATASHEET.md` in each release records
the exact code commit that built it.

## If something goes wrong

The maintainer's playbooks for leaked secrets, account takeover, bad code on
`main`, wrong published data, legal requests and lost local data are in
[`docs/INCIDENT.md`](docs/INCIDENT.md).

## Supported versions

The project is maintained by one person on a best-effort basis; there is no
response-time guarantee. The latest Zenodo version that is not marked as withdrawn is the supported one. All
versions up to and including v2026-12-05 are withdrawn ([docs/CORRECTIONS.md](docs/CORRECTIONS.md)); their DOIs stay.

## Changes offered by strangers

A green tick on a pull request proves nothing: it can change the tests themselves. Read it on GitHub first. Never
check out a stranger's branch, run its gates or open it in Claude Code on the computer that holds the data: its
tests, scripts and `.mcp.json` would run with the owner's rights, beside the policy captures that cannot be
fetched again and the GitHub login.

## Accepted dependency advisories

Open advisories we have assessed and accepted, with the reason. Each is
re-checked whenever Dependabot proposes an update.

| Package (locked) | Advisories | Why accepted | Clears when |
|---|---|---|---|
| `mcp` 1.29.0 | GHSA for OAuth credential leak, cross-resource bearer tokens, cross-origin redirects, `$ref` fetching, StreamableHTTP session exhaustion (fixed in 1.30.0) | Pulled in only by `semgrep`, which pins `mcp==1.29.0` exactly. It runs in CI over this repository's own source; no MCP HTTP client or server is started. Glasshouse's own MCP server (`engine_mcp`, optional `[mcp]` extra, unpinned floor) speaks stdio, not HTTP. | `semgrep` releases with `mcp>=1.30` |
| `wcmatch` 8.5.2 | ReDoS on multi-star patterns (fixed in 11.2; the one of GHSA-5fhc-4v76-7q52 in 13.0.0) | Pulled in only by `semgrep` (`wcmatch~=8.3`). Matches only this repository's own file names in CI; no untrusted names. | `semgrep` allows `wcmatch>=13` |

These tools never ship in a release or run against outside input.
