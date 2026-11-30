<!-- DRAFT data descriptor, Scientific Data format. Prepared for the owner; not submitted anywhere.
Every number carries an HTML comment naming its source. Source keys:
DATASHEET = data/releases/v2026-11-29/DATASHEET.md; COVERAGE = data/releases/v2026-11-29/COVERAGE.json (sums computed over its 67 rows);
README = data/releases/v2026-11-29/README.md; DATAPACKAGE = data/releases/v2026-11-29/datapackage.json (rowCount per resource);
DATA-PAPER = docs/DATA-PAPER.md; CORRECTIONS = docs/CORRECTIONS.md; KNOWN-GAPS = docs/KNOWN-GAPS.md; METHODOLOGY = METHODOLOGY.md. -->

# Glasshouse: archived proxy-voting policies of US fund managers, linked to the votes their funds reported on Form N-PX, 2022–2026

**Authors:** [OWNER TO FILL]
**Affiliations:** [OWNER TO FILL]
**Corresponding author:** [OWNER TO FILL]

## Abstract

Fund managers publish proxy-voting policies, and their US registered funds report every vote on Form N-PX, yet the two records are rarely read together because policies are rewritten in place and earlier versions vanish. Glasshouse is an open dataset that archives dated versions of manager policies and links them to the votes governed by them. Release 2026-11-29 holds 49,563,257 de-duplicated vote lines <!-- DATASHEET: votes rows; DATAPACKAGE: votes -->from 2,341 N-PX filings <!-- COVERAGE: sum of npx_filings -->by 64 institutions <!-- COVERAGE: count of institutions with votes > 0 -->, and 451 archived policy versions <!-- DATASHEET: policy_versions rows -->of 61 institutions <!-- COVERAGE: count with policy_versions > 0 -->. Each vote carries the adviser that cast it, and a policy is paired only with votes of the same adviser at meetings held after the version was demonstrably public. Three derived tables count each decision once. Every row traces to a source filing or archived document, and the dataset records facts only: it makes no finding about any institution. Data are CC BY 4.0 on Zenodo; code is MIT-licensed.

## Background & Summary

Since the SEC's 2022 amendments to Form N-PX, fund votes for periods from 1 July 2023 are filed as structured XML with standard categories, share counts and an issuer/shareholder flag <!-- DATA-PAPER: Background -->. This made fund voting machine-readable at scale. The policies meant to govern those votes have no equivalent filing: they sit on manager websites as PDFs or HTML, are revised, and the earlier version is replaced at the same address. A reader cannot normally recover the policy in force at the time of a given vote, and Internet Archive coverage is partial.

Glasshouse addresses that gap. It combines (i) N-PX votes parsed from SEC EDGAR; (ii) dated, text-identified versions of manager proxy-voting policies, recovered from manager websites, the Internet Archive and the policy appendices printed in fund Statements of Additional Information (SAIs); (iii) 13-F holdings and N-PORT series records; and (iv) a public enforcement record. It handles a second problem: within one institution, different advisers can vote under different policies, so pooling their votes, or comparing one team's votes with another's policy, gives false results <!-- DATA-PAPER: Background -->. The voting adviser is therefore stored on every vote and every policy version.

The release comprises 55,832,290 rows in 16 tables <!-- README: header line -->, in CSV and Parquet. Votes span meetings from 1 July 2022 to 30 June 2026 <!-- DATASHEET: Coverage by N-PX season; COVERAGE: vote_dates -->, of which 12,211,684 lines are 2022–23 lines read from free-text filings and 37,351,573 come from XML filings <!-- DATASHEET: season table, sum of legacy lines (10,055 + 12,201,372 + 257) and of XML lines -->. The legacy lines carry no share counts and no N-PX category (see Usage Notes). The dataset is a register of public records. It does not state why any vote was cast, and it contains no human-approved findings (the `findings` table has 0 rows) <!-- DATASHEET: findings (0 rows) -->.

Intended uses include comparing archived policy text with reported votes by the same adviser, studying how policies change over time, and measuring voting patterns across managers using decision-level tables rather than raw lines.

## Methods

### Sources

Votes: Form N-PX filings on SEC EDGAR, retrieved with a declared, non-impersonating client identifier as the SEC requires <!-- DATA-PAPER: Vote records; METHODOLOGY: sources table -->. Holdings: 13-F and N-PORT filings on EDGAR <!-- DATASHEET: holdings -->. Policies: the manager's own web document, Internet Archive captures, and policy appendices in fund SAIs filed on EDGAR <!-- DATA-PAPER: Policy versions -->. Enforcement actions: public agency records, each marked live or curated snapshot <!-- DATASHEET: enforcement_actions.source_kind -->. Only free public sources are used and no browser impersonation is attempted; sources that block a declared client are not collected and are documented as gaps <!-- CLAUDE.md invariant: honest access; DATA-PAPER: Limitations -->.

XML vote tables (exhibits of up to roughly 120 MB) are read with a streaming parser and every `voteRecord` in a `proxyTable` is kept. Filings of type FUND NOTICE REPORT carry no votes and are skipped <!-- DATA-PAPER: Vote records -->.

### Attribution of votes to the adviser that cast them

A registry (`config/institutions.yaml`, shipped as the `voting_advisers` table) names the voting adviser for each fund registrant, citing the prospectus or SAI statement it comes from. Rules without a source URL are omitted from the release <!-- DATASHEET: voting_advisers; "Unverified voting rules (no source URL): 0 (none omitted)" -->. Rules can be dated (an adviser change on a given day) and can override per fund series. For each vote line the adviser is resolved from the registrant CIK, the fund series and the meeting date: a series rule covering the meeting date wins, then the registrant's dated history, then its default <!-- DATASHEET: Joins and provenance -->. A sub-adviser that votes for another brand's funds is keyed by series only where that series' own SAI gives the sub-adviser's policy, for the period the SAI supports <!-- DATA-PAPER: Adviser attribution -->.

Special keys mark votes that must never be compared with a policy: `UNRESOLVED` (the registry cannot establish the adviser), `EXTERNAL` (series advised by an outside manager), `UNDATED` (the meeting date cannot be placed against a dated rule) and `unlabelled` (no key resolves) <!-- DATASHEET: adviser_key values -->. A NULL key means the institution has no more than one adviser group, so nothing is split <!-- DATASHEET: adviser_key values -->.

### The two-parser rule for 2022–23 text filings

Before the XML form, N-PX was free text. Each 2022–23 filing layout is read by two parsers written independently from one written contract. A row is kept only when both parsers produce it identically over every field the layout prints (14 fields for the ISS layouts, 13 for ProxyEdge). If the parsers disagree on more than 0.5% of any one document's rows, or neither reads any row, the whole filing is rejected and nothing from it is inserted. Inside an accepted document, a meeting with even one disputed row loses all its rows. A further guard, independent of both parsers, watches the alphabetical order of issuers within each fund section; a jump back to an earlier initial letter suggests a missed fund boundary, and the remainder of that section is dropped. Per-document agreement counts and guard counts are stored in the ledger's `legacy_parse` table <!-- METHODOLOGY: Legacy N-PX, "Two parsers, one answer" -->. Votes from the older single-parser HTML route (`vote_source = legacy_html`) are not validated and are not in the release <!-- DATASHEET: Code lists, votes.vote_source -->. Lines the two parsers disputed, or that broke the row-order guard, are dropped (14,961 lines across the parse log), and fund headings that could not be mapped to a fund series are dropped (69 of 595 parsed legacy documents had unmapped headings): the rule is precision over recall <!-- DATASHEET: Known gaps (2022-23 legacy lines) -->.

### De-duplication

N-PX as filed repeats records: the same vote once per share class within an exhibit, and the same series filed in two exhibits for one period. A line restated by a later N-PX/A of the same filer and period (same issuer, CUSIP, meeting, proposal and series) is superseded by it, and the latest amendment wins <!-- DATA-PAPER: Duplicates; CORRECTIONS: 2026-11-19 -->. Such lines are marked `is_duplicate = 1` in the ledger and excluded from every shipped table and count; they are marked, never deleted <!-- DATA-PAPER: Duplicates -->. Ingest marks duplicates before it returns, and the release step refuses to build when the flags do not cover every vote line <!-- CORRECTIONS: 2026-11-18, Fix; METHODOLOGY: dedupe paragraph -->.

### Policy-version dating

A version's identity is its extracted text, not its bytes. Content-delivery networks inject tracking code that changes a file's hash without changing a word; under byte hashing the first build produced 12 phantom versions out of 63 <!-- DATA-PAPER: Policy versions -->. Identity is the SHA-256 of whitespace-normalised text (`identity_sha256`); captures sharing it are one version. A PDF shorter than its declared length or lacking an end-of-file marker is a failed capture, never a new version <!-- DATASHEET: commitments.identity_sha256; DATA-PAPER: Policy versions -->.

Each version carries two dates. The `captured` date is the earliest day the text was demonstrably public: the archive's capture, Glasshouse's own fetch, or, for versions printed in SAIs, the EDGAR filing date of the earliest SAI carrying the text <!-- DATASHEET: policy_versions.captured -->. The `authored` date, where present, is the creation date written into the PDF by the manager's own software <!-- DATASHEET: policy_versions.authored -->; none is later than its capture <!-- DATA-PAPER: Policy dates -->. Pairing uses the capture date: a vote is set against a version only if that version was public on or before the meeting, and only for the same adviser <!-- DATASHEET: Before you compare -->. SAI-printed versions are cut out between fixed headings (a filing where either heading is missing or ambiguous yields nothing), are dated by the earliest filing carrying identical text, and carry their own label (`…-as-printed-in-sai`), never mixed with the website copy <!-- DATA-PAPER: Policy versions -->.

### Derived decision tables

N-PX has one line per fund per ballot item, so a line count weights a decision by how many of a manager's funds held the stock. The tables `proposal_decisions` (shareholder-sponsored proposals), `director_decisions` (management's director nominees) and `pay_decisions` (say-on-pay items) fold lines into one decision per (institution, adviser, company, meeting, item). The position is weighted by shares voted where shares were filed; it is `FOR` if FOR carries at least 95% of FOR plus AGAINST shares, `AGAINST` if it carries 5% or less, and `SPLIT` in between, so a manager's own funds voting both ways is never reported as a single position <!-- DATASHEET: Code lists, position -->. Say-on-pay frequency items (one, two or three years) are shipped with `kind = frequency` and excluded from every count and rate <!-- DATA-PAPER: Derived decision tables -->. In plurality elections a withheld vote may be filed as WITHHOLD or ABSTAIN, a coding choice N-PX does not define, so results report non-support (against plus abstain) beside opposition <!-- DATA-PAPER: Withhold versus abstain -->.

### Provenance

`filings`, `enforcement_actions` and `policy_versions` rows carry a source URL and a retrieval date (policy captures carry `url` and `retrieval_date` in `commitments`). `votes`, `holdings` and `fund_series` rows reach theirs through `accession` to `filings` <!-- DATASHEET: Provenance guarantees; Joins and provenance -->. Enforcement rows carry a `resolution_type` from a closed enumeration; pending dockets are `allegation` and ambiguous rows are `unverified` <!-- DATASHEET: Provenance guarantees -->. Output of language models is advisory only and is never written to the ledger or the release; operator-internal tables are not published <!-- CLAUDE.md invariants; README: What is NOT here -->.

## Data Records

The dataset is deposited on Zenodo, version 2026-11-29, DOI 10.5281/zenodo.24657219; all versions are under the concept DOI 10.5281/zenodo.24321606 <!-- DATA-PAPER: Data availability -->. The licence is CC BY 4.0 <!-- README -->. Files are in `facts/` as Parquet and CSV (large tables as gzip-compressed CSV). `datapackage.json` defines every column; `MANIFEST.sha256` lists a checksum for every file except itself; `DATASHEET.md` documents code lists, coverage and limits; `COVERAGE.json` gives per-institution counts by kind of vote <!-- README; DATASHEET: Integrity -->. The release was built from git commit 90aca5d <!-- DATAPACKAGE: git_commit -->.

| Table | Rows | Key columns | Content |
|---|--:|---|---|
| `institutions` | 67 <!-- DATAPACKAGE --> | `id` | Tracked institutions (registry); 64 have votes on file <!-- COVERAGE --> |
| `filings` | 14,538 <!-- DATAPACKAGE --> | `accession`, `cik`, `institution_id`, `form_type`, `source_url`, `retrieval_date` | Source filings (N-PX, 13F-HR, NPORT-P) |
| `votes` | 49,563,257 <!-- DATAPACKAGE --> | `id`, `accession`, `vote_series`, `meeting_date`, `how_voted`, `shares_voted`, `adviser_key`, `legacy_format` | One row per vote record, de-duplicated, cast votes only |
| `proposal_decisions` | 327,436 <!-- DATAPACKAGE --> | `proposal_id`, `institution_id`, `adviser_key`, `meeting_date`, `position`, `weight_basis` | One decision per shareholder-sponsored proposal (derived) |
| `director_decisions` | 4,897,079 <!-- DATAPACKAGE --> | same pattern, plus `vote_id`, `accession` | One decision per director-nominee item (derived) |
| `pay_decisions` | 413,960 <!-- DATAPACKAGE --> | `pay_id`, `kind`, `position`, `adviser_key` | One decision per say-on-pay item, approval and frequency (derived) |
| `policy_versions` | 451 <!-- DATAPACKAGE --> | `commitment_id`, `institution`, `adviser_key`, `captured`, `authored`, `identity_sha256` | One row per archived policy version, by text identity |
| `commitments` | 549 <!-- DATAPACKAGE --> | `id`, `url`, `sha256`, `identity_sha256`, `wayback_timestamp`, `doc_created_at` | Every policy capture, with URL and retrieval date |
| `voting_advisers` | 1,473 <!-- DATAPACKAGE --> | `registrant_cik`, `series_id`, `adviser_key`, `from`, source | Registrant/series to adviser rules, each with a source |
| `voting_scope_notes` | 212 <!-- DATAPACKAGE --> | institution | Per-institution caveats to read before pooling |
| `holdings` | 580,106 <!-- DATAPACKAGE --> | `id`, `accession`, `cusip`, `value_usd`, `shares` | 13-F / N-PORT holdings |
| `fund_series` | 18,204 <!-- DATAPACKAGE --> | `series_id`, `accession`, `lei` | Fund series with LEIs |
| `enforcement_actions` | 14,922 <!-- DATAPACKAGE --> | `id`, `agency`, `resolution_type`, `source_url`, `retrieval_date` | Public enforcement record |
| `entities`, `entity_cusips` | 18 and 18 <!-- DATAPACKAGE --> | `id`, `cusip` | Resolved issuer identities and CUSIP map |
| `findings` | 0 <!-- DATAPACKAGE --> | `fingerprint`, `status` | Human-approved claims only; none in this release |

Votes join to their filing by `votes.accession = filings.accession`, and to the fund series by `vote_series` and `accession` together, because `fund_series` has one row per series per filing <!-- DATASHEET: Joins and provenance -->.

**Coverage by kind of vote** (shipped lines): director elections 20,217,358; other management proposals 25,837,130; say-on-pay 1,923,785; shareholder proposals 1,584,984 <!-- COVERAGE: sums of votes_by_kind -->. Three institutions ship say-on-pay votes only, and three institutions in the registry ship holdings but no votes <!-- DATASHEET: Coverage table -->.

**Coverage by season** (meetings 1 July to 30 June; legacy lines / XML lines) <!-- DATASHEET: Coverage by N-PX season -->:

| Season | Legacy lines | XML lines |
|---|--:|--:|
| 2021-22 | 10,055 | 0 |
| 2022-23 | 12,201,372 | 285 |
| 2023-24 | 257 | 12,303,981 |
| 2024-25 | 0 | 11,865,866 |
| 2025-26 | 0 | 13,176,909 |
| date not machine-readable | 0 | 4,531 |
| undated | 0 | 1 |

## Technical Validation

**Integrity of the bundle.** Every shipped file is listed in `MANIFEST.sha256`; the release was verified against it after build with no failures <!-- DATA-PAPER: Technical validation, Checksums -->. The manifest is not signed and proves only that files match the manifest <!-- DATASHEET: Integrity of this bundle -->.

**Two-parser agreement gate.** For 2022–23 text filings, a row ships only if two independently written parsers agree on every printed field; a filing with more than 0.5% disagreement is rejected whole, and a meeting containing any disputed row is dropped (see Methods). Promotion of each layout followed hand-sampling of shipped rows against the source filing, recorded in the repository's notes <!-- METHODOLOGY: Legacy N-PX; KNOWN-GAPS: items (e), (l), (n) -->.

**Dedupe guard.** Release builds and the maintenance check (`glasshouse doctor`) refuse to proceed when any vote is newer than the last duplicate-marking run, so stale flags cannot reach a release <!-- METHODOLOGY: dedupe paragraph; CORRECTIONS: 2026-11-18 Fix -->. Earlier test releases once shipped repeated lines because marking had not been re-run: 0.62% to 0.69% of shipped votes in releases 2026-11-17.2 to 2026-11-18.2, and 290 superseded lines (0.001%) in three further releases <!-- CORRECTIONS: 2026-11-18 and 2026-11-19 tables -->. Each shipped vote id of release 2026-11-29 is a non-duplicate <!-- DATA-PAPER: Duplicate guard and a correction -->.

**Integrity checks and tests.** Automated tests cover the duplicate filter, adviser resolution (overlapping or malformed dated rules stop the build), the temporal pairing guard, the split threshold and the frequency-item exclusion; a static check rejects code that writes a ledger record without a source URL <!-- DATA-PAPER: Technical validation; CLAUDE.md: gates -->. The `glasshouse integrity` command checks ledger invariants (for example, that enforcement rows have a resolution type from the closed list) <!-- CLAUDE.md: Invariants and gates -->.

**Provenance on every row.** `filings`, `enforcement_actions` and `commitments` rows carry a source URL (`url` for commitments) and a retrieval date; votes, holdings and fund series trace to them by accession <!-- DATASHEET: Provenance guarantees -->.

**Policy dating checks.** Manager-authored dates exist for many website versions; none postdates its capture and none inverts the order of versions <!-- DATA-PAPER: Policy dates -->. Tools flag a version authored more than 30 days before its first capture, since its true public window then opens earlier <!-- DATA-PAPER: Policy versions -->.

**Desk verify.** Any analytical draft written from the dataset is re-checked by `glasshouse desk verify`: every factual sentence must carry a claim (quote, absence, statistic, proposal or enforcement) that is re-executed against the query engine; uncited figures, unbacked quotations and words asserting motive or wrongdoing are rejected. A verified draft is an unpublished lead and publication remains a human act <!-- METHODOLOGY: "Drafts are machine-checked" -->.

**Public corrections log.** Every error found in a published release is recorded in `docs/CORRECTIONS.md` with the releases affected, its size and the release that fixes it. Published Zenodo files are not altered; corrections are added to the description of each affected version <!-- CORRECTIONS: preamble and fix notes -->. It records three corrections to date: duplicate lines shipped as distinct votes (2026-11-18), votes restated by an N-PX/A shipped twice (2026-11-19) and a coverage-count error in `COVERAGE.json` (2026-11-24) <!-- CORRECTIONS: three entries -->.

**Source-side limit.** Some 2025–2026 Dimensional N-PX exhibits (CIKs 355437 and 1816125) contain exactly 500,000 `proxyTable` records in the SEC file itself and appear capped; counts for those filings are lower bounds <!-- DATA-PAPER: Truncated filings -->.

### Measured accuracy (random-sample audit)

A seeded random sample of the shipped vote lines was re-checked against the SEC filing each line cites (seed 20261130; docs/ACCURACY.md) <!-- ACCURACY.md: Reproduce -->. For 400 lines drawn from the 37,351,573 lines read from XML N-PX filings, an independent parser written for the audit (sharing no code with ingestion) compared CUSIP, meeting date, vote description, vote cast, shares voted, management recommendation and fund series: all 400 matched, giving an exact Clopper-Pearson 95% upper bound on the error rate of 0.92% <!-- ACCURACY.md: Results, xml -->. For 100 lines drawn from the 12,211,684 lines read from 2022-23 text filings, a weaker check (issuer name and vote cast present in the cited filing's meeting block) found all 100 consistent, an upper bound of 3.62% <!-- ACCURACY.md: Results, legacy -->. The first pass of the check reported 12 non-matching lines; on inspection, 10 were filings the SEC server did not return in time and 2 were say-on-pay frequency votes printed as "One Year" and stored as "1 YEAR"; the checker was corrected and the retry matched every line. The audit measures agreement with the filings, not the filings' own accuracy. Separately, 100 adviser attributions drawn with the same seed (46 distinct registry rules, 19 fund families) were judged by a reviewer against fund-specific SEC filings: 95 were supported, none was contradicted and 5 could not be proven either way, an upper bound of 3.62%, or 11.28% if the 5 are counted as wrong <!-- ACCURACY.md: Results, attribution -->. All 5 are Vanguard funds in an Investor Choice programme, in which shareholders may direct their share of the vote to other policies; how such votes appear in N-PX is an open question recorded as a known gap <!-- KNOWN-GAPS.md: adviser-attribution audit follow-ups -->.

## Usage Notes

1. **Group by `adviser_key` before comparing anything with a policy.** Never pair `UNRESOLVED`, `EXTERNAL`, `UNDATED` or `unlabelled` votes with a policy <!-- DATASHEET: Before you compare -->.
2. **Pair a policy version only with votes at meetings on or after its capture date, by the same adviser.** The capture date is a "public by" date, so a version's true start can be earlier <!-- DATASHEET: Before you compare; DATA-PAPER: Limitations -->.
3. **Legacy lines are line-weighted.** The 12,211,684 lines from 2022–23 text filings carry no share counts (`shares_voted` is NULL) and no N-PX category, so those meetings are absent from the director and say-on-pay tables and their decisions are weighted by line count (`weight_basis = 'lines'`). Their rates are not comparable with share-weighted rates from July 2023, and line counts of the two eras measure different things <!-- DATASHEET: Known gaps (2022-23 legacy lines); DATA-PAPER: Release filter -->.
4. **Funds on file, not whole firms.** Coverage is a set of named fund registrants per institution, not the whole firm. Three institutions ship say-on-pay votes only, and three registry institutions ship holdings but no votes <!-- DATA-PAPER: Coverage by institution; DATASHEET: Coverage table -->. `voting_scope_notes` (212 rows) holds the per-institution caveats and should be read before pooling <!-- DATAPACKAGE: voting_scope_notes -->.
5. **Leads, not findings.** The dataset records acts, dates, amounts and votes and never motive. N-PX never records why a vote was cast, so a vote that differs from a policy's wording is a lead for reading the proxy statement, not evidence of a breach. Theme tags are lexical. Confirm each proposal's text and the in-force policy version against the linked primary source before publishing any claim. The `findings` table is empty in this release <!-- README: Leads, not findings; DATASHEET: How to read; DATA-PAPER: Usage notes -->.
6. **Use decision tables for rates**, not raw lines. `SPLIT` and `NONE` items belong in neither numerator nor denominator of a rate and are reported beside it <!-- DATASHEET: Code lists -->.
7. **Compare director and pay results over time with non-support**, not opposition, unless the withhold/abstain coding is shown to be stable <!-- DATA-PAPER: Usage notes -->.
8. **Known gaps.** Layouts not parsed in 2022–23 (several managers' own tables and some single-fund filings), proxy contests, and unmapped fund headings are absent; some managers' website policy copies are missing, so earlier text comes from SAIs that give at best one edition a year; some large voters are absent because their sources cannot be retrieved honestly or votes sit in other firms' trusts without a series-level statement of who votes; N-PX has a reporting lag of up to 14 months after the meeting. Absence of data means no data, not a clean record. The manager-by-manager list is `docs/KNOWN-GAPS.md` in the repository <!-- DATASHEET: Known gaps; KNOWN-GAPS; DATA-PAPER: Limitations -->.
9. **Other cautions.** `isin_country` is the country that issued the ISIN, not the company's home. `management_recommendation` is shipped as filed and is known to be unreliable. Never sum `shares_voted` without `is_duplicate = 0` (the release already applies it) <!-- DATASHEET: table notes -->.
10. **Corrections** are welcomed through issues on the code repository, naming the table, the row and the primary-source link <!-- README: Corrections -->.

## Code Availability

All ingest, de-duplication, attribution and release code is public at https://github.com/glasshouse-records/promises-kept-or-not under the MIT licence. `glasshouse release` rebuilds the bundle from the ledger and `glasshouse restore` loads a bundle into a working ledger; the DATASHEET records the exact commit (90aca5d) <!-- DATA-PAPER: Code availability; DATASHEET header -->.

## Data Availability

Zenodo, version 2026-11-29: DOI 10.5281/zenodo.24657219. All versions (concept DOI): 10.5281/zenodo.24321606. Licence CC BY 4.0 <!-- DATA-PAPER: Data availability -->.

## Acknowledgements

[OWNER TO FILL]

## Author contributions

[OWNER TO FILL]

## Competing interests

[OWNER TO FILL]

## References

[OWNER TO FILL: cite the SEC Form N-PX amendments (2022), the Zenodo record, and any related work the owner wishes to cite.]
