# Glasshouse Methodology

How the record is made, what counts as what, and where it is weak. Errors found in published
versions are in [docs/CORRECTIONS.md](docs/CORRECTIONS.md), gaps in
[docs/KNOWN-GAPS.md](docs/KNOWN-GAPS.md).

---

## What is recorded

1. **What managers say:** their published proxy-voting policies, archived in dated versions.
2. **What their US funds do:** proxy votes (SEC Form N-PX) and holdings (13-F, N-PORT).
3. **Enforcement actions from two official lists**, see below.

Every vote, filing, holding, policy capture and enforcement action carries `source_url` (or `url`) and
`retrieval_date`, or belongs to a filing that does. The register of managers, the names of companies and the
scope notes are the project's own; the notes cite the filings they rest on. The record says what was written and how votes were cast. It cannot say why.

## Enforcement actions

Only two lists are published, because they name the organisation themselves and link to the case.
**Most Federal Reserve actions are supervisory orders without any fine:** of 1,557, 284 mention a money
penalty. An entry is not a penalty unless its text says so.

- **Federal Reserve enforcement actions** (the Board's own CSV). Rows that name a person, or
  that may name one, are left out. A list with changed columns or a cut-off row is refused. An order
  that has ended says so. The Board's list has no column for amounts, so `penalty_usd` is empty in all of them; an amount the list names stands in `description`. Notices that only announce a proceeding are left out.
- **EPA's enforcement database** (ECHO bulk file), for the companies in `fossil.py`: the
  defendant's name must equal the company's, the case must be concluded with a penalty. Known
  namesakes are left out (`_LISTED_SINCE` in `epa_echo.py`). With several defendants the amount is the case's. Subsidiaries
  are not matched to their parents, so this undercounts.

`resolution_type` is `administrative_action` or `civil_violation`. Neither is a criminal
conviction. A list that suddenly loses more than a tenth of its rows is refused, and a row that
the authority takes off its list is withdrawn. Until 2026-12 other sources were in the table
too; they are withdrawn, see CORRECTIONS. Which sources may be published is one closed list in
the code (`PUBLISHABLE_ENFORCEMENT_SQL`).

## The evidence engine

`engine.py` builds a derived index (`data/engine.db`, rebuildable, never a
source of truth) that every question goes through:

- **The unit is the proposal, not the ballot line.** N-PX reports one line per
  fund per ballot item. Rates over
  lines weight a proposal by how many of a manager's funds hold the stock;
  the engine counts each decision once. Two share classes, or two filings that word one
  item differently, still give two rows (about 2% of the rows with a theme). A row that rests on less than 5% of the
  shares the manager voted at that meeting is left out: mostly it is the same item in other words from a small fund, at a proxy fight the other side's voting card. The position is SHARE-weighted:
  funds routinely file a sliver the other way (mostly under 4% of shares at State
  Street), so the minority side must carry at least 5% of shares voted before
  the position is `SPLIT`. Where a filer lost the decimal point in a batch of lines, the count is
  read as meant (twelve filings, `docs/KNOWN-GAPS.md`). Counting lines instead called 1,147 State Street and
  959 BlackRock proposals split and dropped them from every rate; share
  weighting leaves 32 and 35 (counted on 2026-12-30). `SPLIT` is outside the support rate
  (FOR / (FOR + AGAINST)) and reported beside it.
- **Coverage is some of a manager's fund registrants, rarely all** (`COVERAGE.json` counts the filings).
  Figures describe "the funds on file", not the firm.
- **Scope is shareholder-sponsored proposals** (`vote_source = SECURITY
  HOLDER`), de-duplicated. That mark is the filer's own. In China, Italy and Brazil it mostly stands on
  routine items, such as directors named by a controlling shareholder, and filers set it differently from
  year to year (BlackRock marked thousands of Chinese items in 2023-24 and none in 2025-26, so its rate over
  everything "fell" while its votes at US companies did not). **Never quote a support rate over all
  shareholder proposals: use one theme, or US companies.** Where a filer left the mark blank, or a filing is
  known to set it wrongly (`UNUSABLE_LABELS`), an item counts only if its title begins by calling itself a
  shareholder proposal; the others are missing here, see KNOWN-GAPS. The scope is also **management's director nominees**
  (`vote_source = ISSUER`, category `DIRECTOR ELECTIONS`) in a separate table
  with their own tools. Where a filing shows that rivals stood for the board of a US company, the whole election is left out
  of it: the filings do not say reliably whose candidate a nominee is. Seats on the board of a US company are never
  shareholder proposals here, whatever the filer calls them. The filers' category also holds some items that are no
  nominee (discharge votes, board size, auditors). Director items are counted per nominee item as filed
  and per meeting; `opposed` is AGAINST or WITHHOLD, share-weighted. N-PX
  never records the reason for a vote, so a director-opposition rate cannot
  be attributed to any one policy provision (diversity, overboarding, pay).
  Managers are compared on shared MEETINGS (CUSIP + date), not on matched
  nominees: filers word nominee items differently. Other management
  proposals stay in the ledger but are not indexed.
  Each director item carries `isin_country`, the first two letters of the
  ISIN on its fund lines. That is the country that *issued the ISIN*, not
  where the company is run (a Cayman-registered company is `KY`); it is NULL
  where no line has an ISIN, the prefix is malformed, or the lines disagree.
  The director tools accept `country=` (`US`, `US,CA` or `non-US`); items with
  no usable country are excluded then, and the number excluded is stated in
  the result's caveats. `director_record` splits US / non-US / unknown.
  **Policy market scope.** Some policy documents cover one market only
  (Vanguard's "Proxy voting policy for U.S. portfolio companies"). Where a
  document's own words say so, the registry records `markets` and the quote
  (`markets_evidence`), and `say_vs_do` sets that version only against votes
  whose ISIN country is in that scope, reporting how many were left out and how
  many had no usable country. For a US-only scope a vote with no ISIN country
  counts if its CUSIP starts with a digit (US or Canadian issuers, so some
  Canadian companies can be counted); a letter-first CUSIP does not. Scope is
  never inferred from a file name: where the document does not say, it is
  unrecorded and votes in all markets are counted, and the result says so.
  **Withhold vs abstain is the filer's coding, not ours.** In a US plurality
  election a withheld vote can be filed as WITHHOLD (counted in `opposed`) or
  as ABSTAIN, and N-PX does not define the choice; a change of filing agent
  changed it (BlackRock BIS, US ISINs, calendar years: `opposed` 1,202 in 2024
  against 563 in 2025 while `abstain` went from 167 to 570). The director tools
  therefore also report `not_supported` = `opposed` + `abstain` and
  `non_support_rate` = `not_supported` / (`for` + `opposed` + `abstain`); SPLIT
  and NONE items are in neither, as for `opposed`. A result that lists several
  periods of one group carries a `CODING SHIFT` caveat, with the abstain counts,
  whenever the abstain share of `not_supported` differs by more than 15 points
  between two of them (and one holds at least 30 abstain items): `opposed` is
  then not comparable across the periods. For comparisons over time use
  non-support. `peers` and `director_peers` accept
  `institution=` (and `adviser=`) to show one group's row without changing any figure.
  **Say-on-pay is a third indexed category.** `pay_record` covers management items filed under N-PX category SECTION 14A SAY-ON-PAY VOTES (one row per manager and adviser per ballot item, same grouping, `is_duplicate = 0`, `adviser=`, `country=` and `CODING SHIFT` rules as director votes); say-on-pay *frequency* items (1/2/3 years) are not for/against, so they are excluded from every count and reported only as `frequency_items`.
- **Peer comparison is on identical proposals.** `peers` matches the same
  ballot item across managers by company, meeting date and the proposal's
  significant words. Matching is deliberately strict: an unmatched proposal
  costs a comparison; a false merge would compare votes on different items.
- **Say is time-aligned to do.** A vote is set only against the policy
  version archived on or before the meeting date. Capture dates are "public
  by", so the true window opens earlier and votes just before a capture are
  attributed to the previous version.

- **What a proposal asked for.** Themes are found by words in the title, and a title can hide its
  direction. Two rules take items out of every rate: wording that asks to undo or attack the
  theme ("cease", "rescind", "risks of DEI"), and unclear direction: where at least three
  managers that usually support the theme voted and fewer than one in five of them voted
  for it, or where a title both sides have used was not supported by most of them. A wording that was not
  judged itself becomes unclear too when it is the same item as an unclear one. A short list of climate and
  labour wordings that plainly ask for more is never called unclear; other themes have no such list.
  **The rule leaves out real requests**, mostly unpopular ones: in a review of all titles about two thirds of the
  lobbying items, a quarter of the climate items and a tenth of the human-rights items set apart were plain requests for more. Give a
  rate with and without them; the tools say how many items were left out. Words also miss requests: a search
  with looser words finds up to 7,500 decisions that touch climate and are not in the climate theme (ending
  fossil-fuel underwriting, "just transition", Scope 3). Direction is judged by the wording a filing prints, so
  one ballot item printed in two ways can count for one manager and be set apart for another. Two managers' rates can therefore
  cover different ballots; compare them on the same ballots with `peers`. Both cases read `is_rollback` in the engine and
  `oppositional` in the published tables.
- **What a theme holds.** The word lists are `THEMES` in `src/glasshouse/contradictions.py`. `board-diversity` is only about who sits on the board; civil-rights audits
  and workforce reports are not in it. "Alternative emissions reporting" is a climate request, not a
  shareholder's alternative to one. Payments in a merger (golden parachutes) are not yearly pay
  votes and are counted apart in `pay_record`.
- **How far to trust a theme.** A reviewer read every title of every theme (2026-12-29). Of the titles that
  carry a theme, fewer than 2 in 100 were on the wrong side or unclear. Titles that should carry one and do not
  are the weak side: the voting agent's wording decides, so one item can count for one manager and be missing
  for another.

  | Theme | wrong side or unclear among the counted | same item tagged for others, missing here |
  |---|--:|--:|
  | climate | 1.6% | 8.6% |
  | human-rights | 0.1% | 5.4% |
  | lobbying-disclosure | under 0.1% | 3.3% |
  | board-diversity | 0 | 3.7% |
  | nature | 0 | 5.2% |
  | labor-rights | 0 | 6.9% |

  `nature` does not hold plastics, packaging, pesticides or deep-sea mining. `anti-corruption` holds nothing.
- **Whose funds a filing holds.** Some trusts carry funds of many unrelated firms. For the trusts
  marked `shared_trust` in `config/institutions.yaml`, only the funds that a rule assigns to the
  manager are counted; the others are published without an `institution_id`.
- **Shifted filings.** One filing of 2024 (0001623632-24-001418) gives the record date where the
  meeting date belongs. It is not used. Neither are the filings and single funds listed with their reasons in
  `UNUSABLE_FILINGS` and `UNUSABLE_FUNDS` (`ledger.py`): votes a filer took back in an amendment, or filed
  again under a second trust. The build looks for others by comparing each filing's dates
  with everyone else's for the same companies, and a release is refused while one is left.
- **A sentence that is gone from a policy** is looked for in every later archived version of the
  same document, also reworded. The search compares words, not meaning, so it can miss a rule
  that was rewritten completely. That is why a text built from it says that the sentence is in none
  of the later archived versions, and that this does not show that the policy changed.

**Stories.** An AI agent may only pick records; `story.py` writes every sentence from them and
states which innocent explanations remain (other ballots, abstentions, funds whose adviser is not on
record, what the other managers did). It refuses what the record does not carry: fewer than 20 votes
or votes at fewer than five companies, counts in which two filings may report the same ballot, a
sentence that a later version still holds. **It never sets a policy text beside votes.** A fact type
for that was tested by independent attackers three times and each time made innocent managers look
like liars: a program cannot tell what a sentence promises, for which companies and until when. The
data for such a comparison is here; drawing it needs a person who has read the whole policy. A second
agent tries to refute the text. The firm is asked for its answer. Nothing counts as released
without the owner's signature on that exact text. How often the program or an agent goes wrong is
measured on `tests/known_cases.py`, an invented record with innocent cases that look guilty and
with planted text.

**Which adviser votes.** One institution can hold fund registrants whose
shares are voted by different advisers under different published policies
(T. Rowe Price: TRPA and TRPIM, which run controls against sharing proxy
decisions). `config/institutions.yaml` names the voting adviser per registrant
(`adviser_key`, with the prospectus cited in `adviser_source`) and the adviser
that owns each policy document. Only an explicit `adviser_key` separates
advisers; a free-text `adviser` label alone does not. For an institution with
two or more known advisers the engine never aggregates lines voted by different
advisers into one item: each adviser's decision is its own row, peers tools
list each as `institution/ADVISER`, every vote tool takes `adviser=` (an
unknown adviser is refused), and an unscoped answer carries a POOLED ADVISERS
caveat. Tools that pair policy text with votes (`say_vs_do`) refuse without
`adviser=` and use only that adviser's documents; `policy_in_force` needs the
adviser or document. Registrants with no `adviser_key`
are "unknown", not assumed to share anyone's policy.

The group is resolved per vote line, not per registrant: a registrant's
`adviser_key` is its default; `adviser_key_history` (inclusive `from`/`until`
ISO dates, compared with the MEETING date) and `series_adviser` (per fund
series, optionally dated) override it, in that order (first of all a rule for single companies, `issuer_adviser`, so far only for the bank shares of State Street and BNY Mellon; series rule, then
history, then default). A meeting date that does not parse, on a series or
registrant that has any dated rule, resolves to `UNDATED`: its own group, never
paired with a policy (the adviser in force cannot be told). Meeting dates are normalised to ISO only through the month-first forms filers use (M/D/YYYY, M/D/YY) and YYYYMMDD, and only when the result is a real calendar date; anything else is kept as filed and counted as 'date not machine-readable'. A day-first reading is never taken: the one filing whose first field exceeds 12 (0001135428-24-000121) prints a minute there (`30/07/2023` for a 7 December meeting, `00/24/2024`), so no date can be read from it. Rule bounds are
validated at build (ISO days, `from` <= `until`, no overlaps) and a bad rule
stops the build. A policy document takes its key the same way, from its own
`adviser_key_history`, on each version's CAPTURE date (the day the text was
demonstrably public), not its authored date: a policy is often written days
before it takes effect (Vanguard's VPM text was authored 2026-01-06, effective
2026-01-12). Tools say when a version was authored over 30 days before its
first capture, and how many votes precede an adviser's first archived text.
Vote lines with no key on record are a group of their own (`unlabelled`)
whenever the institution has any keyed registrant or document. An institution
is multi-group when its lines resolve to
two or more keys, its documents carry two or more keys, or a document's key is
none of the registrants' keys (a policy that does not govern the votes on
file: Deutsche's DWS Investment GmbH letter versus US trusts voted by DIMA).
Pairing tools use only documents keyed to the adviser asked for and refuse,
rather than fall back to another group's text, when that adviser has none.
The key `EXTERNAL` marks series advised by an outside manager: a group like
any other, never paired with any policy document. An institution's
`voting_scope_notes` are appended verbatim as caveats to its vote and policy
tool results.

### SAI-printed policy versions (added 2026-11-18)

Where a sub-adviser's own website has no archive history (Geode, Wellington),
the funds it votes for reproduce its proxy policy in an appendix of their
Statement of Additional Information (EDGAR forms 485BPOS). For these managers
Glasshouse extracts that one section from each SAI, between two configured
heading texts, and records it as a policy version under a SEPARATE document
label (`...-as-printed-in-sai`; the source is shown as `edgar-sai`), never
under the website PDF's label, because the printed formatting differs and a
shared label would invent alternating versions. The date of such a version is
the EDGAR filing date of the earliest filing carrying that text, and it means
only that the text was public by that day: it is not the date the manager wrote
or adopted it. Version identity is the extracted section text, ignoring all
whitespace and (for Wellington) printed page numbers; identical text in later
filings is the same version. If a start heading is not found cleanly, or the end
heading does not follow it, that filing yields nothing (a multi-SAI filing that
prints the section several times is accepted only when every copy is identical).

A website HTML page whose navigation or trademark spacing changes between captures would mint phantom versions if the whole page were the text. A commitment label may therefore carry `body: {start, end}` (config/institutions.yaml): the policy text is the span from the first `start` match to the first `end` match after it, whitespace-normalised, and version identity, sentences and quote checks use only that span. A capture where either marker does not match is unreadable (never a new version, never the full page) and is logged. Currently used for American Century's website page. For every label, identity text also has whitespace removed before a trademark sign (®, ™, ©), because that spacing never changes meaning. Identity text also maps typographic quotes (‘ ’ “ ”) to ASCII, writes every dash (em, en, or a spaced hyphen) as one form, and removes a space between a number and "%" ("15 %" = "15%"): none of that changes meaning. The normaliser is versioned (`commitments.identity_version`); when it changes, the backfill recomputes every stored identity from the local file (rows with no file keep their stored hash and are logged).

**Declared reprints.** An SAI appendix is re-printed in each annual update, sometimes with page-break or typesetting differences only. A human who has diffed an edition against its predecessor and found no wording change may declare it in config under that label: `sai_appendix.reprints: [{accession, same_as_previous: true, reason, checked}]`. The reprint's capture is kept (row and file, never deleted, id never reused) and is marked `commitments.reprint_of` = the id of the edition it reprints; it takes that edition's `identity_sha256`, so it is not a new version, and the earlier edition stays dated by its own earliest filing (`public_by`). Removing the declaration restores the capture's own identity at the next backfill. A reprint is never declared if any word of policy changed; the reason is written in the config and the check date recorded. One shared helper (`contradictions.commitment_identity`) computes identity for the engine, release, site, dataset, newsroom and timeline; the release's `policy_versions.text_sha256` is the hash of exactly that text. The ledger's own `text_sha256` is unchanged (whole page, whitespace only).
Filings that cannot be extracted are therefore missing versions, not guesses;
a policy edit between two extracted filings is dated to the later one's
filing, so the version in force may have been public earlier than shown.

### Sites that refuse, and what stands in for them

Some managers' sites answer a program that says honestly what it is with a refusal (403) or a block
page: corporate.vanguard.com (since 2026-12-21, at every address tried), parametricportfolio.com,
morganstanley.com/im, eatonvance.com, nuveen.com, nb.com, pgim.com, manulifeim.com and wisdomtree.com.
Glasshouse does not change its identification to get in. A refusal is not proof that a document was
withdrawn. Where a fund's SAI prints the manager's policy, that text is archived under a label ending in
`-as-printed-in-sai`; otherwise the gap stands in [docs/KNOWN-GAPS.md](docs/KNOWN-GAPS.md).

Who votes for which fund, which filings say so, and what was left out is written down per manager in
`voting_advisers` and `voting_scope_notes`. How many votes of each manager are on file, from which
years, and who cast them is counted in each version's `COVERAGE.json`. Figures that used to stand here
were notes of the day they were written; they are in the history of this file.

## Data sources

| Source | What | Access |
|---|---|---|
| SEC EDGAR N-PX | Proxy votes | free, contact in the User-Agent |
| SEC EDGAR 13-F, N-PORT | Holdings | free |
| SEC EDGAR 485BPOS, N-CEN | Who votes for which fund; policies printed in SAIs | free |
| Managers' websites, Wayback Machine | Voting policies | free |
| Federal Reserve, EPA ECHO | Enforcement actions, see above | free |

Glasshouse does not imitate a browser or get round a block. Where a site refuses, the record
says so and stays incomplete.

A captured page is stored as a policy version only if it still looks like that policy. A page
that shares too little with the archived versions, or an error page, is kept apart for a person
to look at, because storing it would read as "the policy was withdrawn".

## Reading the filings

### N-PX parsing notes

- Vote tables are separate XML exhibits in the filing directory (65–124 MB),
  namespace `http://www.sec.gov/edgar/document/npxproxy/informationtable`;
  parsed with a streaming parser (lxml `iterparse`), never regex.
- `primary_doc.xml` is the cover page: series IDs, names, LEIs. Filings with
  `reportType = FUND NOTICE REPORT` are cover-only notices with no votes.
- One `proxyTable` may contain **multiple** `voteRecord` elements; all are
  parsed.
- **Duplicate vote records are endemic in N-PX as filed** (found 2026-06-11
  during an editorial audit): the same voteRecord repeated within one
  exhibit (one copy per share class) and the same series' votes filed in
  two exhibits of the same period — 107,088 of 2,158,394 ingested rows
  (9.3% of rows — 350,732 of 3,765,999 as of 2026-11). Rows are kept as filed but marked `is_duplicate`; every analytic
  query excludes them. N-PX ingest re-runs the marking before it returns, and `glasshouse release` and `glasshouse doctor` refuse/err when any vote is newer than the last dedupe run. **Never sum `shares_voted` without this filter.**
  A run cut short by `--max-tables` marks that filing `partial` and the next normal ingest replaces its votes; `glasshouse ingest npx --reingest <accession,...> --reason "..."` does the same for named filings and logs the reason in `ingest_runs`.
  Rows where identical share counts appear FOR and AGAINST the same
  proposal are additionally excluded from divergence visuals as likely
  as-filed duplication, pending verification.
- `managementRecommendation` values look inconsistent with proxy-statement
  norms in some rows (e.g. "FOR" on shareholder proposals). Glasshouse
  reports the field verbatim with its accession; any published claim that
  leans on the management recommendation must first be verified against the
  issuer's proxy statement.

### Legacy N-PX, July 2022 – June 2023

Before the XML form (votes from July 2023), N-PX was free text. The 2022-23 year is
being read from three filer layouts: Broadridge ProxyEdge text, ISS "FORM N-Px REPORT"
text, and ISS HTML tables. Research notes: `docs/research/legacy-npx.md`. ISS text also arrives as Courier HTML paragraphs
(one `<P>` per line, spaces as `&nbsp;`); it is converted line for line to plain text before
both parsers read it.

- **Two parsers, one answer.** Each layout is read by two parsers written independently
  from one written contract. A row is kept only when both produce it identically over
  every field the layout prints (14 for the ISS layouts: fund heading, issuer, ticker,
  security ID, meeting date and type, record date, recommendation column, proxy card,
  proposal number and text, recommendation, vote, sponsor; 13 for ProxyEdge). If the
  parsers disagree on more than 0.5% of any one document's rows, or neither parser
  reads any row, the whole filing is rejected and nothing from it is inserted.
  Per-document agreement counts are in the `legacy_parse` table. Inside an accepted
  document, a meeting with even one disputed row loses all its rows. A further check,
  independent of both parsers, watches the alphabetical order of issuers within each
  fund section. Only letters count; digits and punctuation collate unpredictably. A
  jump back to an earlier initial letter means a fund boundary may have been missed,
  and the rest of that section is dropped. There are two exceptions. ProxyEdge
  sometimes prints one or two meetings first, out of order: when the rest of the
  section is sorted, only those head meetings are dropped. A run that repeats earlier
  rows of the same section field for field (an as-filed repeat) is kept. The counts
  of every guard, and the parser version, are stored per document in `legacy_parse`.
- **Wrong header period (2026-11-27).** Only filings whose EDGAR header period is
  2023-06-30 were read, but some filers print a wrong period in the header (JPMorgan's
  0001438934-23-000406 says 2022-06-30 for a July 2022 - June 2023 report). A
  filed-2023-07-01..2024-06-30 filing with another header period counts as a 2022-23
  report only if BOTH (1) its document states a reporting period of July 1, 2022 through
  June 30, 2023 (any common phrasing: month names or numeric dates, "through", "to" or a
  dash) and (2) at least 99% of its parseable meeting dates fall in 2022-07-01..2023-06-30
  and none fall after it. Otherwise it is skipped: late refilings of 2021-22 and earlier
  fail both. An accepted filing's period is stored as 2023-06-30 and `filings.notes` keeps
  the header value and the evidence. Rule: `ingest/legacy_period.py`. Mapping rules are
  untouched: funds that do not map to the filing's own header series stay dropped.
- **Franklin Templeton's ISS HTML variant (2026-11-23).** Franklin's own filings print the
  ISS HTML columns in ordinary table cells and split tables at page breaks marked
  `<!-- PAGEBREAK_START -->`. Only when nothing but such a marked break lies between two
  tables does a meeting continue into the next one. A page break can cut a meeting badly:
  a proposal row split in two (its first half would carry truncated text), the issuer block
  split before its record date or meeting type, a column header split in two, or a
  Ticker/Security ID row after the header. Every such meeting is dropped whole, never
  patched (about 1 meeting in 7 in these filings). Other filers' documents read exactly as
  before. Checked by a skeptical review and by hand: 15 of 15 parsed rows and 40 of 40
  stored votes right, including the fund.
- **`report_type` values for legacy filings** (these are parse verdicts, not N-PX cover
  values): `LEGACY_PROXYEDGE`, `LEGACY_ISS` (ISS text), `LEGACY_ISSHTML` (accepted);
  the same with `_REJECTED` (gate failed, or nothing parsed: see `legacy_parse`);
  `LEGACY_NO_COVER` (a pre-XML filing not ingested); `LEGACY_PARSED` (the older
  single-parser path, Fidelity tables).
- **Fund → series** only through the filing's own SGML header: exact normalised name
  match, or one trailing " - SUFFIX" removed. Trademark marks ("(R)", "(SM)", "(TM)",
  ®, ™, ℠) are removed from both sides first. Failing that, a heading may map through
  `config/legacy_series_aliases.csv`: 298 hand-reviewed (registrant CIK, heading) →
  series entries, e.g. John Hancock's "3347 JHFII …" codes, "CREF Stock" → "Stock
  Account", "T. Rowe Price"/trust-name prefixes. An alias counts only if its series is
  listed in that filing's own header. No fuzzy matching. A heading that still does not
  match is dropped and counted, so recall is knowingly incomplete.
  **Second candidate source (added 2026-11-27; applies on the next re-ingest of a filing):**
  the SEC's own open dataset "Investment Company Series and Class Information" (annual
  CSVs, 2022 and 2023, `src/glasshouse/ingest/sec_series.py`, cached in
  `data/cache/sec_series/`). A heading maps through it only if (1) the filing's own header
  gives NO candidate for that heading (a header name that is ambiguous counts as a
  candidate), (2) no reviewed alias exists for that (registrant CIK, heading), (3) the
  series belongs, per the dataset, to the SAME registrant CIK as the filing, and (4) the
  heading equals exactly one series name there after the same normalisation as the header
  path (trademark marks, whitespace, case; ISS-family headings also try one trailing
  " - SUFFIX" removed, as for the header). Two series with the same normalised name under
  one registrant leave the heading unmapped. No fuzzy matching. Rows mapped this way are
  recorded in `legacy_parse.series_fallback` as `[(heading, series id, rows)]` per
  filing document; the stored vote row itself has no such flag, so identify them by
  `accession` plus `vote_series` in that list.
  **Single-fund registrant rule (added 2026-11-27; applies on the next re-ingest):** closed-end
  funds have no series id. When a filing's SGML header lists NO series at all AND, across all
  of the filing's documents, the agreed rows carry exactly ONE fund heading (same
  normalisation as the header path), those rows are stored with `vote_series` = "" (empty),
  exactly as the XML-era N-PX rows of such funds are, and attributed to the filing's registrant
  CIK. Two or more headings, or any series in the header, leave every heading unmapped as
  before. Each use is recorded in `legacy_parse.series_fallback` as `[(heading, "", rows)]`
  (the empty series id marks this rule).
- **Dropped on purpose:** every row of a proxy contest: a card label, a "Dissident
  Recommendation" column, or a meeting typed "Proxy Contest". ISS often prints the
  dissident's card under a "Management Recommendation" header, e.g. Illumina 2023-05-25,
  where Icahn's slate would otherwise be read as management's recommendation. Also
  dropped: Vanguard's 2023 pilot voting-policy sections ("FUND NAME - GLASS LEWIS ESG
  POLICY", "- COMPANY BOARD-ALIGNED POLICY", "- NOT VOTING POLICY", "- VANGUARD-ADVISED
  FUNDS POLICY"). They split one fund's shares across policies, and stored under the
  fund they would look like contradictory votes by one fund. Then: votes outside a closed vocabulary (e.g. "None", "N/A",
  "Take No Action"); unknown sponsors; unparseable meeting dates.
- **"Issue No." layout (opt-in `--legacy-issueno`, promoted 2026-11-23).** Schwab, VanEck,
  Hartford and Russell print a fourth layout (column header "Issue No. Description
  Proponent Mgmt Rec Vote Cast"; Hartford wraps it in HTML, Russell in SGML-table
  markup). Same two-parser/14-field agreement gate, guards and header-only fund mapping
  as above (`legacy_format` `issueno`, `report_type` `LEGACY_ISSUENO`). Every row of a
  meeting typed as a contest is dropped; only For, Against, Abstain, Withhold, 1/2/3
  Year(s) and TNA votes are kept ("N/A", "Echo Vote" and anything else are dropped);
  proponents Mgmt/MGMT and ShrHoldr map to issuer / security holder and any other (N/A)
  drops the row. Only meetings printed "Voted" give votes: every row of an "Unvoted",
  "Take No Action" or "Echo Vote" meeting is dropped (the vote column of an unvoted meeting
  holds instructions that were never cast). `for_against_management` is the filer's own column (N/A is NULL).
  Security IDs are kept only if the CUSIP/CINS or ISIN check digit validates (SEDOL is
  not kept). Promoted 2026-11-23 after a skeptical review (which found and fixed the
  unvoted-meeting rule) and a hand check of stored rows against the filings (14 of 14
  correct, including wrapped descriptions). ISS text printed as Courier HTML paragraphs
  (Morgan Stanley) is converted line for line and read by the ISS text pair; a paragraph
  holding a line break or tab is refused rather than converted.
- **"Issue No." layout as HTML tables (`legacy_format` `issueno_html`, promoted
  2026-11-23).** Putnam (Franklin Templeton) and Neuberger Berman export the same layout as
  HTML tables, one cell per field. Two further parsers, written independently from one
  contract, read each field by its column position under the printed label; everything
  after them (agreement gate, guards, Voted-only meetings, vocabularies, security-id
  checks, header-only fund mapping) is the text layout's. A "Registrant" row ends the
  current fund; a line break inside a cell is a space; a description wrapped onto a row of
  its own drops the whole meeting. Neuberger prints no Country of Trade (country is
  empty). Any date with a first part above 12 in a meeting row rejects the document.
  Promoted after a skeptical review (which found that both parsers carried a fund across a
  registrant change; fixed and tested) and a hand check against the filings: 14 of 14
  stored rows correct field by field, and 54 of 54 under the right fund.
- **"Registrant Voted" layout (`legacy_format` `regvoted`, promoted 2026-11-27).** Global X
  prints `Proposal / Proposed by / Mgt. Position / Registrant Voted` in plain text: issuer line,
  ` Security ID:` (bare CUSIP/CINS or ISIN, typed by length and check-digit validated, never
  repaired), `Meeting Date:` (DD-Mon-YY), then proposals ending in proponent, recommendation and
  `Voted - X`. Two parsers written independently from one contract (amendments R1-R5) read it;
  only rows both read identically are kept, through the same gate, guards and header-only fund
  mapping as the "Issue No." layout. "Take No Action" and "Non-Voting" rows (agenda notes) are
  dropped and counted, as in the ISS layouts. A `Meeting Date:` line with no issuer above it
  continues the previous company only directly after one of its proposals or a repeated page
  header; anything else drops the meeting (review found both parsers could otherwise give one
  company's votes to the one before). One filing (0001135428-23-000255), 97,562 lines.
  Promoted after that review and hand checks: 18 stored rows field by field and one split vote
  (Visa 2023 independent-chair proposal) under the right fund in all 6 funds.
- **"Registrant Voted" as HTML tables (`legacy_format` `regvoted_html`, promoted
  2026-11-27).** SEI prints the same columns as HTML tables for The Advisors' Inner Circle
  Fund III (GQG and other advisers' series), one N-PX per fund; some filings put the issuer,
  Security ID and Meeting Date lines between the tables, and some print no proposal numbers.
  Two parsers written independently from one contract (rules H1-H9, amendments HR1-HR8) read
  the document as one stream of table rows and stand-alone lines; a proposal is closed by the
  row carrying its proponent, recommendation and vote, from closed lists. A proposal cut by a
  page break is dropped together with its continuation (review found both parsers otherwise
  emitted the continuation as a proposal of its own); a meeting with an unlisted vote value,
  an id the contract does not read, a dissident or management-nominee item, or two identical
  proposal texts is dropped whole. Where the filer prints the item number inside the text
  cell (`5.1.1 Reelect ...`, `A1 Elect ...`) it stays part of `vote_description` as printed.
  `Issuer` is read as a management item. 17 filings, 67,701 lines; both parsers agree on every
  row. Promoted after that review and a 16-row hand sample against the filings.
- **Federated Hermes' flat table (`legacy_format` `fedflat`, promoted 2026-11-27).** Federated
  prints one HTML table row per vote, every field in its own labelled column (Issuer Name ...
  Ballot Issue Number, Proposal Text, Proponent, Mgmt Reco, Vote Cast, Fund Name[, Logical
  Ballot Status]). Two parsers written independently from one contract (rules F1-F6) read the
  rows by header label; a row whose values fall outside closed lists is dropped and counted,
  never repaired (a row missing one source cell shifts left and always fails those lists).
  Dates are month-first: no date in these filings has a first part above 12, 56,582 rows
  have a second part above 12, and every record date precedes its meeting date. The fund is a
  cell on every row, so the issuer-order guard does not apply (one filing prints its
  alphabetical runs in reverse page order); the disputed-meeting guard does. TNA, Do Not Vote
  and N/A votes and N/A (non-voting note) proponents are dropped. 17 filings, 84,418 lines
  (69,909 after dedupe: two are N-PX/A restatements); both parsers agree on every row.
  Promoted after review (no blockers) and a 12-row hand sample against the filings.
- **Dodge & Cox's table (`legacy_format` `dodgecox`, promoted 2026-11-27).** Dodge & Cox Funds
  file one N-PX per fund: per meeting an issuer paragraph, a header table (Ticker, Security ID,
  Meeting Date, Meeting Type, Record Date) and a proposals table `# | Proposal | Mgt Rec |
  Vote Cast | Sponsor`. Two parsers written independently from one contract (rules D1-D9)
  agree on all 8,420 rows of the 5 filings with votes (Income and Global Bond report none).
  A text-only row continues the proposal above it (7 such rows, all genuine wraps); a row
  outside the closed lists is dropped (4 rows printed with recommendation `Three` and a
  garbled text). 'None' and 'Did Not Vote' votes are dropped; a 'None' recommendation leaves
  the recommendation empty while the vote is kept (75 rows). The Stock and Balanced funds
  print one Alphabet item (1i) three times in one meeting with Abstain, Against and For: all
  three are kept as printed, so that item is a split vote. Grupo Televisa and Micro Focus
  each print two meetings with the same security, date and type; identical rows across them
  are marked duplicates (7 lines). 8,113 lines (8,106 after dedupe). Promoted after review
  (no blockers) and a 12-row hand sample against the filings.
- **Columns.** `legacy_format` is `proxyedge`, `iss_text`, `iss_html`, `issueno`, `issueno_html`, `regvoted`, `regvoted_html`, `fedflat` or `dodgecox` (NULL for XML
  rows). `proposal_number` is the item number as printed (2022-23 legacy lines only; NULL
  on XML lines): a fund can print two different items with identical text at one meeting
  (Principal Funds 04/26/2023 prints one item 56 times, once per sub-fund; 'Instructions if
  Meeting is Held on Second Call' appears as items 4 and 33), and the number keeps them apart in
  de-duplication, N-PX/A supersession and the engine's decision groups. It is also NULL where
  the filing prints no number (23,772 'regvoted_html' lines, mostly SEI's 0001135428-23-000229):
  there identical-text items cannot be told apart and are treated as before. `shares_voted` is NULL:
  these formats print no share counts.
  `management_recommendation` has the XML meaning: whether THIS vote went with (FOR)
  or against (AGAINST) management, not what management recommended. ProxyEdge prints
  it ("For"/"Against" Management) and it is copied. In the ISS layouts it is computed
  from the printed recommendation (under a "Mgt Rec" column only) and the vote: the
  same → FOR; plainly opposite (For vs Against/Withhold, or two different frequencies)
  → AGAINST; an abstention where management recommended For or Against → AGAINST (as
  most XML filers and ProxyEdge code it); anything else (Do Not Vote, no printed
  recommendation) → empty.
  `cusip`/`isin`: the printed security ID is kept only when it is a 9-character CUSIP
  or a 12-character ISIN whose check digit validates. A US/CA ISIN also yields its
  embedded CUSIP. Anything else (placeholders, lists, codes missing a leading zero) is
  stored empty, never repaired.
  `for_against_management` comes only from ProxyEdge, which prints it; it is NULL
  elsewhere and never derived.
- **Line counts are not comparable to XML rows.** With no share counts, the duplicate
  marking groups identical lines, so sub-adviser sleeves of one series that voted alike
  collapse into one line. Filers that repeat a meeting (e.g. Principal LifeTime prints
  some meetings once per fund-of-funds holder) are kept as filed. Count meetings or
  proposals, not lines.
- **`retrieval_date`** is the day the filing was parsed into the ledger. The documents
  may have been downloaded earlier into the local cache. The bytes are SEC's, unchanged,
  at the filing's `source_url`.
- **What is published.** Lines on which two parsers agree. Lines read by one parser only stay in the
  working ledger.

## Limitations

- 13-F captures only US-listed shares, options on them and some convertible bonds, never short sales, of managers above $100M AUM;
  shorts, derivatives, fixed income, and non-US positions are excluded.
- N-PX reporting periods are annual (July–June), filed by end of August;
  vote data lags the meeting by up to 14 months.
- Adviser labels rest on fund documents that AI agents read and cite in `voting_advisers`;
  see [docs/ACCURACY.md](docs/ACCURACY.md) for what was checked, and what that check could not find (the release it sampled is withdrawn).
- The title and theme of a proposal are not its full text. Read the proxy statement before drawing
  a conclusion.
