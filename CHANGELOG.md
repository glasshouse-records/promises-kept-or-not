# Changelog

All notable changes to the Glasshouse dataset and tooling. The **dataset** is
versioned by release date (`release/v<DATE>/`); each release is checksummed
(`MANIFEST.sha256`) and self-describing (`datapackage.json`, `DATASHEET.md`).

## 2027-01-02 (doi:10.5281/zenodo.25904995)

- Audit of December 2026: most of the enforcement table is withdrawn, the counting rules for
  directions, themes, shared trusts and adviser keys are corrected, and the parts that could accuse
  someone without a check were removed. What was wrong in published versions, with numbers:
  [docs/CORRECTIONS.md](docs/CORRECTIONS.md).
- Engine: a manager whose minority side carries exactly 5% of shares voted is now
  `SPLIT`, as METHODOLOGY.md states ("at least 5%"); the code had called it FOR /
  AGAINST. Affects only proposals at exactly the boundary, after the next
  `glasshouse engine build`. Found by mutation testing (`scripts/mutate.sh`).
- 13-F ingest: an XML comment inside an info table no longer aborts the filer's
  ingest; a failed listing or download is skipped, writes no filing row, and is
  retried on the next run instead of ending the run.
- `entities.resolve`: two equally good fuzzy candidates are an ambiguity and resolve
  to nothing (it used to take the first in table order); only the chosen candidate is
  logged as accepted.
- N-PX, N-PORT and 13-F parsing: an unescaped `&` in a filer's XML no longer
  deletes text ("AT&T INC" read as "AT INC"); it is repaired to `&amp;` before
  parsing and logged. No published value was affected (checked against the ledger).

## Correction (2026-11-18)

Releases 2026-11-17.2, 2026-11-17.3, 2026-11-18 and 2026-11-18.2 shipped repeated
N-PX vote lines as distinct votes (0.62–0.69% of shipped votes; mostly Dimensional).
Details and per-release counts: [docs/CORRECTIONS.md](docs/CORRECTIONS.md). Ingest now
marks duplicates itself, and release and doctor refuse stale duplicate flags.

## v1 (2026-06-29) — first public release candidate

The cleanest, best-documented machine-readable record of what major financial
institutions **say** (archived proxy-voting / stewardship policies) versus what
they **do** (SEC N-PX votes, 13-F / N-PORT holdings), plus the enforcement
record.

**Coverage**
- 14 systemic asset managers with full *say + do* (~91% of tracked voting AUM):
  BlackRock, Vanguard, State Street, Fidelity, J.P. Morgan AM, Goldman Sachs AM,
  BNY, Invesco, UBS AM, T. Rowe Price, Franklin Templeton, DWS, Northern Trust,
  BNP Paribas AM.
- ~3.2M de-duplicated proxy votes (2023–2025; earlier years for some filers),
  ~580k holdings, ~14k enforcement actions, versioned policy snapshots.

**Trust & provenance**
- Every row carries `source_url` + `retrieval_date`; votes de-duplicated; the
  public release contains cast votes only and human-approved findings only
  (currently 0 published — the data ships as facts, not accusations).
- Independently verifiable (`sha256sum -c MANIFEST.sha256`); spot-checked
  against EDGAR ground truth.

**Hardening (pre-release audit)** — fixed false-positive / disclosure classes:
binding-commitment validation (no TOC fragments / non-commitments), anti-DEI
polarity guard, OFAC-SDN name-join exclusion, company-name conflation,
normalizer over-collapse, and removal of non-votes + a local-path column from
the public release.

_Publication is the maintainer's decision; see docs/PUBLISHING.md._
