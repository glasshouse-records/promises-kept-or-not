# Corrections

Every error found in a published release is recorded here: what was wrong, which
releases carry it, how big it is, and which release fixes it. Published files on
Zenodo cannot be changed. On 2026-12-26 the files of all 14 versions (2026-11-17 to 2026-12-05) were
closed to downloads because of the errors listed below. Their pages and DOIs stay. Since 2026-12-28 each page
says that the version is withdrawn, in place of its old description. Version 2027-01-02 (doi:10.5281/zenodo.25904995)
is the first one with the corrections of December 2026 listed below. If you hold an older copy,
do not use it before reading this page.

Found an error? Report it with the "Report a data error" form on the code
repository's Issues page (github.com/glasshouse-records/promises-kept-or-not/issues/new/choose).
Each confirmed report is recorded here.

## 2026-12-30: what a second review found

Three AI reviewers checked samples of the repaired data against the original filings before it was to be
published again, and two more checked it after the next repair. No person has reviewed it. The errors below are in v2026-12-05 too, and were counted there.
Earlier releases come from the same code; they were not counted one by one.

**Votes under the name of a firm that did not cast them, or may not have.**

- **State Street: 69,161 vote lines at companies that own a bank, and 208 shareholder-proposal, 5,010 director and 601
  executive-pay decisions.** Since October 2023 its fund documents say that the funds' own Board, not State Street, votes the shares of
  "certain bank and bank holding company securities", by the policy of the adviser ISS. The data showed these votes as State
  Street's, for example at Bank of America, Wells Fargo and Goldman Sachs. From July 2023 on they now say `UNRESOLVED`:
  the documents do not name the banks, the list is our own inference, and State Street may have cast some of these votes itself.
- **BNY Mellon: 2,289 of its 18,594 vote lines were cast by an outside firm,** Fayez Sarofim & Co., which votes the BNY Mellon
  Appreciation Fund by its own procedures. A note said so, but the votes counted as BNY's. 2,256 of them
  now say `EXTERNAL`. The other funds are voted by Newton, a BNY subsidiary, by its own policy (`NEWTON`). 1,377 lines say
  `UNRESOLVED`: 1,221 at companies that own a bank (33 of them of the Appreciation Fund), because BNY leaves certain bank shares
  to ISS and does not name the banks, and 156 of a fund that Newton and Mellon run side by side.
- **First Trust: 4,717 vote lines.** Ten of its funds leave the voting to another firm (Energy Income
  Partners 3,332 lines; Confluence 634; Janus Henderson 279; Stonebridge 113; First Trust Capital Management
  91; TCW 50), and one reported 218 lines of funds it had taken over. They were labelled `FIRST_TRUST`. The
  yearly filing holds one document per fund, and only the first had been read.
- **Wellington: 1,511 lines** of one fund (Hartford Climate Opportunities Fund, 2025-26), which Wellington and Schroders
  run side by side: the filing does not say who cast which vote.
- **Principal: 4,635 lines** of one fund (International Fund I, S000007083) were labelled `PRINCIPAL`. Until
  2024 its only sub-adviser was Origin Asset Management; those lines now say `ORIGIN` or `UNRESOLVED`.
- **Schwab: 66,791 lines** stood under the name "Charles Schwab Trust Company". That company cast none of them. The
  funds' votes are cast by Charles Schwab Investment Management, Inc. (Schwab Asset Management).
- **Northern Trust: 48,398 lines** of two funds (Global Sustainability Index Fund, U.S. Quality ESG Fund) are voted by
  Northern Trust, but by ISS's guidelines for socially responsible investors. The data said that one policy applies to
  all funds, and mixed these votes with the others: many decisions read `SPLIT` only because of them. They now
  carry the key `NTI_SRI`.
- **Putnam:** votes before each trust's first SAI on file had no label under Franklin Templeton, which did not
  own Putnam yet. They now say `PUTNAM_EARLIER`.

**Seats on the board counted as shareholder proposals.** In a proxy fight filers mark the candidates as shareholder items: 8,799
rows of `proposal_decisions` at US companies or on US-listed shares (7,739 of them marked `isin_country` = US), most of them at Walt Disney (2024-04-03), Norfolk Southern (2024-05-09), Crown
Castle (2024-05-22) and Phillips 66 (2025-05-21). They are votes on persons, and they changed the support rate over all
shareholder proposals at US companies: State Street showed 22.8% instead of 18.8%, Vanguard Capital Management 13.4%
instead of 8.6%, BlackRock's stewardship team (`BIS`) 9.4% instead of 8.2%. These rows are now left out.

**One manager on both sides of one question.** A proxy fight has two voting cards, and some funds report a few shares on the
other side's card, where the item is worded differently. That sliver stood as a decision of its own: State Street was shown FOR
and AGAINST one report on lobbying at Norfolk Southern; the FOR was 590 of 1.5 million shares. A decision resting on
less than 5% of the shares a manager voted at the meeting is now left out.

**Two shares counted as two million.** Twelve filings of 2024 lost the decimal point in batches of about 500 lines: 3458.000000
became 3458000000. In 8,025 lines of `votes` the share count is therefore a million times too large, and the few shares in such a
line outvoted all others. 175 decisions were wrong because of it: one of Capital Group (pay at Adobe, 2024-04-17) and 174 of New York
Life's funds (150 on directors, 18 on shareholder proposals, 6 on pay). Outside firms cast 27 of the 174 (`EXTERNAL`), among them 17 of
the 18 on shareholder proposals; the other 147 are IndexIQ's (`INDEXIQ`). 31 said FOR and are AGAINST, all of them IndexIQ's: for
example on eight directors of Cummins (2024-05-14), on five of Cadence Design Systems (2024-05-02) and on pay at Avangrid (2023-07-18).
The other 144 said FOR (110) or AGAINST (34) and are `SPLIT`. The decisions are now weighted with the counts as they were meant, and
all 175 were recalculated from the original filings. `votes` still shows the counts as filed; the filings are listed in
[KNOWN-GAPS.md](KNOWN-GAPS.md).

**A shareholder proposal shown as a vote on pay.** At Meta (2026-05-27) a shareholder asked for a yearly vote on pay. 13 rows of
`pay_decisions` showed the votes on that request as votes on Meta's pay itself. Items of shareholders are now left out there.

**Shareholder decisions counted for or against the wrong cause.** The title sounds like a request for more
climate action or disclosure, the proposal asks for the opposite or for less:

- Walt Disney, 2026-03-18, return on investment from climate commitments: 31 decisions (24 AGAINST, 7 ABSTAIN).
- Exxon Mobil, 2023-05-31, "Additional Carbon Capture and Storage and Emissions Report": 8 decisions (7 AGAINST, 1 FOR).
- Evolution AB, donation "to facilitate lobbying": 38 decisions (30 AGAINST, 7 NONE, 1 ABSTAIN).

**Management's own items published as shareholder proposals.** One J.P. Morgan filing (0001193125-26-375638) marks
director elections, auditors and pay as proposed by shareholders: 270 decisions, 255 of them FOR.

**Nominees of the other side in a proxy fight published as management's nominees.** At least 369 rows of
`director_decisions` at 32 meetings, for example Walt Disney, 2024-04-03, and Starbucks, 2024-03-13. Elections at US companies are now left out where a filing shows
that rivals stood; a contest that no filing on hand marks can still be in the table.

**Shareholder decisions missing without a word**, because the filer left out who proposed an item, or marked
every item as management's: Global X from July 2023 to June 2025 (none, against 1,803 in the year before), Diamond Hill
from July 2023 to June 2024 (none), Artisan from July 2024 to June 2025 (none, nor any director decisions).

**Votes that the filer had taken back or filed under the wrong fund, counted as well.** American Century 7,400 lines,
Invesco 901, Columbia 659, Pioneer 37, State Street 15, Bank of America 6. For PGIM's Advanced Series Trust the 170,588 lines
of the first report were used, not the restatement of 2026-11-25 (0000814679-26-000098).

**"Withheld" read as no vote.** 52 lines spell it "Withheld" or "WITHOLD" (Vanguard 28, MFS 24). The decisions
that rest on them said NONE, or FOR.

**`mgmt_rec` said WITH or AGAINST in 927 decisions in which no vote was cast** (`position` = NONE; 916 WITH, 11 AGAINST).

**`enforcement_actions`.**

- One of the 44 EPA rows is another company: "IMPERIAL OIL COMPANY" (02-1990-0237, $2,500) is an oil blender in New
  Jersey, not Canada's Imperial Oil. **That row is retracted.** Seven rows for Phillips 66 (1991 to 1998) and one for Marathon
  Petroleum (1989) are older than the listed companies of that name. They are withdrawn.
- None of the 44 EPA links opened its case.
- `penalty_usd` was 0 in all 1,564 Federal Reserve rows, although 284 of them are about a fine. The field is now empty
  there. Most rows (1,280) name no fine at all: they are agreements and orders, so "penalty" was the wrong word for them.
- Four Federal Reserve rows showed a fine as one organisation's that was assessed on several parties together. Two orders against
  JPMorgan Chase of 2013-01-14 stood as one.

**Support rates over "all shareholder proposals".** The search page showed them. That category holds every item a filer marks
that way, among them tens of thousands of routine elections in China and Taiwan, and filers changed how they mark them. Such a
rate says nothing about a manager. The page now shows rates only by theme or for US companies.

**Fix.** Each error has a test (`tests/test_review_2026_12.py` and the tests of the parts concerned). No corrected
release has been published yet.

## 2026-12-24: most of the enforcement table is withdrawn

**Do not use `enforcement_actions` from any release up to and including v2026-12-05.**
The counts here are for v2026-12-05, which held 14,922 rows; earlier releases carry the same
kinds of rows. 13,314 should not have been published, in four groups:

- **236 rows typed by hand from memory-like notes, never checked** (`source_kind` =
  `curated_snapshot`). They named companies as having paid penalties or settled bribery,
  antitrust or securities cases, and linked only to general list pages. The project's own
  notes said they were not to be published until checked; the code did not enforce it. Of 29
  checked against outside sources on 2026-12-23, 2 were right, 17 were wrong in some detail,
  6 could not be confirmed and 4 were contradicted by the sources. **All 236 are withdrawn.
  The entries on Blue Owl Capital, Baxter International, Biogen and Uber are retracted as
  contradicted by the sources**; the entries on Merck, Abbott, Leighton/CIMIC, Tyson and Coal
  India are retracted because no evidence for them was found. No conclusion about any company
  may be drawn from these rows.
- **482 rows from the US Justice Department's index of FCPA cases** (`DOJ (FCPA)`). They were
  labelled `unverified`, gave invented 1 January dates, and roughly 300 of them named private
  individuals in the `company_name` column. All withdrawn: penalties
  against people are not recorded. (Names of board candidates do appear in `director_decisions`, as
  the companies' own ballots print them.)
- **30 court cases** (`Federal docket ...`) listed as pending allegations against BlackRock,
  State Street or Vanguard. They were text-search hits. The firm is named in the title of only 2 of
  the 30 cases (both Vanguard); whether it is a party was never checked, nor whether the case was
  still open, and the links led only to the court site's front page. **All 30 are retracted.**
- **12,566 copies of US sanctions-list entries** (`OFAC ...`), which included ships and
  aircraft and kept names after the US Treasury removed them. Withdrawn: use the Treasury's own
  current list.

**What remains.** About 1,600 rows from two official lists that name the organisation: the Federal Reserve
(1,564 rows in v2026-12-05) and EPA (44). Of these, 13 more should not have been there: five Federal Reserve
rows only announced a proceeding (Daiwa Bank 1995, four BCCI companies 1991), three stood twice, and five
EPA rows (four Chevron, one Occidental) are no longer shown as concluded cases with a penalty. See also the
entry of 2026-12-30. Federal Reserve rows now carry a
working link (1,532 did not) and say when an order was terminated (1,228 were when
checked, and the table did not say so).

**Not affected by this.** Votes, holdings and policy versions; for those see the next entry.

**Fix.** Publication is now by a closed list of sources (`PUBLISHABLE_ENFORCEMENT_SQL` in
`src/glasshouse/ledger.py`), pinned by `tests/test_enforcement_boundary.py`.

## 2026-12-24: votes, themes and holdings read wrongly

Found by an audit of the whole project and counted in the files of v2026-12-05. Earlier releases
come from the same code and carry the same kinds of error; they were not counted one by one.

**`votes`: 14,769 lines counted twice.** They repeat a vote that another line
already holds. 10,696 come from one Federated Hermes filing (0001623632-24-001418) that gives the
record date where the meeting date belongs, so its votes also stand on the wrong day (609
shareholder, 955 pay and 7,639 director decisions). The others: Invesco 3,358, J.P. Morgan 299, WisdomTree 117, VanEck 82,
Morgan Stanley 77, GQG 71, First Trust 69.

**`proposal_decisions`: 6,445 decisions under the name of a manager whose votes they are not.**
Funds of other firms share a trust with that manager's funds and are filed in one report. GQG
5,266 (of its 5,787 decisions), Wellington 937, Parametric 242. The rows say `adviser_key` =
`unlabelled`; whoever grouped by `institution_id` alone got a wrong record for these three.
The same funds stand under these names in the other tables: `votes` GQG 257,246 of 275,861 lines, Wellington
85,406 of 276,056, Parametric 33,569 of 178,340; `director_decisions` 88,102, 19,077 and 2,724;
`pay_decisions` 9,121, 954 and 94. The coverage list (`DATASHEET.md`, `COVERAGE.json`) gives the
three totals as if they were these managers' own, and no date range for GQG.

**WisdomTree: 7,582 shareholder, 7,005 pay and 121,647 director decisions, and 1,189,379 vote lines, without a warning.** WisdomTree Asset Management casts none of these
votes itself; its funds' sub-advisers do. The rows had an empty `adviser_key` and now say `EXTERNAL`.

**Themes: 2,285 decisions counted on the wrong side or on an unclear one.** 439 are votes on
proposals that ask to *undo* climate or human-rights commitments (433 of them AGAINST) and were
counted as votes on proposals in favour. 1,846 are on proposals whose title does not show the direction
(1,763 AGAINST). Both are now set apart (`oppositional`). In the other direction, 181
decisions on "alternative emissions reporting" had been set apart and are counted again. On climate, 33 of
97 support rates (one per manager and adviser, with at least 10 votes for or against in v2026-12-05, without
WisdomTree and rows labelled `unlabelled`) move by more than 2 points, all upwards. With those rows it is 38 of 116, one of them downwards. If the items of unclear direction stay counted, only 10 move that far; the
others move because such items are now left out. That rule is cautious and can also leave out a
real request (`METHODOLOGY.md`), so those old rates were uncertain, not proven wrong. The largest move outside
`board-diversity` is 19 points (`human-rights`, Domini, 31 votes).

**Themes: 2,390 decisions did not belong to their theme**: 2,082 to `board-diversity`, 308 to
`human-rights`. 422 were missing from `board-diversity`. Rates on `board-diversity` in v2026-12-05 should
not be used: 38 of 42 (45 of 50 with WisdomTree and `unlabelled`) move by more than 2 points, by up to 64, and most now rest on few votes.

**`position` of 405 shareholder, 4,611 director and 78 pay decisions.** Of the 405, 57 abstentions were shown as
something else; 20 were wrong because other firms' votes were mixed in, and 14 of these showed the opposite
vote; the others stood on the wrong side of the 5% rule. Of the director decisions, 3,596 said FOR and are SPLIT
(most: Vanguard 2,300 of the 4,611, John Hancock 718, Wellington 586).

**`mgmt_rec` said MIXED in 5,157 decisions** although nearly all shares went one way: 4,133 were with
management, 1,024 against it.

**`pay_decisions`: votes on payments in a takeover** (11,962 rows) stood among the
yearly votes on pay. They are now a kind of their own, `merger`.

**`holdings`: 643 lines of one T. Rowe Price filing** (0001897612-26-000460) give the value in thousands
of dollars, not dollars. The 827 lines of two N-PORT reports belong to single funds of Vanguard and BlackRock
and include derivatives, and some filers mark convertible notes as shares: read
`filings.form_type` and `title_class` before using an amount.

**`filings`: 11 filings carry a wrong period.** Ten say 2022-06-30 instead of 2023-06-30 (nine of American
Century, one of J.P. Morgan), one of Allspring says 2023-06-01; together 577,767 vote lines. The meeting dates are right.

**Fix.** The rules are repaired and tested (`tests/test_attack_votes.py`, `tests/test_attack_round4.py`,
`tests/test_attack_round5.py`). No corrected release has been published yet.

## 2026-12-05: a 5% minority was labelled FOR / AGAINST, not SPLIT

**What was wrong.** METHODOLOGY.md says a manager's position on a proposal is SPLIT
when the minority side carries at least 5% of what was voted. The code called a
minority of exactly 5% FOR or AGAINST. Found by mutation testing
(`scripts/mutate.sh`), which checks that the tests notice small changes to the code.

**Which releases, how many decisions.** Every release since the rule was added
(2026-11-16), i.e. v2026-11-17 onwards; checked row by row in v2026-11-29 and
v2026-11-30. 21 of 328,490 rows in `proposal_decisions`: 14 labelled FOR and 7
labelled AGAINST that should read SPLIT. All 21 are line-weighted (`weight_basis` =
`lines`, the 2022-23 filings that print no share counts; 1 from 2022, 20 from 2023):
13 Victory Capital, 5 J.P. Morgan, 2 American Century, 1 PGIM. No share-weighted
decision (0 of 224,626), director vote or pay vote sits on the boundary.

**Effect.** Only the `position` of those 21 rows, and rates computed from them, are
affected. The vote lines themselves (issuer, proposal, how voted, counts) are as
filed. Line-weighted 2022-23 decisions are already marked as not comparable with
share-weighted ones.

**Fix.** `engine.position_from_shares` now treats a minority of exactly 5% as SPLIT,
pinned by tests in `tests/test_engine_rates.py`. Release v2026-12-05 (built from
commit 8c9340d; doi:10.5281/zenodo.25390585, published 2026-12-18) carries the corrected
labels; published Zenodo files are not changed.

## 2026-11-30: voting-choice funds carried a single adviser key

**What was wrong.** In v2026-11-29 and earlier, lines of 32 voting-choice fund series
(Vanguard Investor Choice participants) carried a single adviser key (VANGUARD, VPM or
VCM) although shareholders could direct their pro-rata share of each vote to other
policies (Company Board-Aligned, Egan-Jones Wealth-Focused, Glass Lewis ESG, Mirror).
The N-PX does not mark which lines were directed, so the key claimed every line was
voted under Vanguard's own policy. Evidence: SAI Appendix B
(https://www.sec.gov/Archives/edgar/data/36405/000003640526000181/f45032d1.htm) and the
497 supplements cited per fund in `config/institutions.yaml`.

**Which releases, how many lines.** v2026-11-29 and earlier: 1,346,775 shipped lines of 32
series (of 5,745,763 Vanguard lines; 2.7% of all 49,563,257) carried a key that
claimed one policy: 392,078 VANGUARD, 738,517 VPM, 216,180 VCM. Each series is UNRESOLVED from the earliest SEC filing
that names it as participating (2023-02-01, 2023-12-05, 2024-11-18, 2025-05-29,
2025-10-21 or 2026-01-14); dates are filing dates, not pilot windows, so lines in the
gaps between pilots are UNRESOLVED too.

**Effect.** Only the `adviser_key` of those lines and the groupings built on it
(engine tools, policy-versus-vote comparisons for Vanguard) were affected; the votes
themselves (issuer, proposal, shares, how voted) are as filed. Three of the 32 are
listed in Appendix B and the 497 as "S&P Mid-Cap 600", a name no Vanguard fund has;
they are the trust's only 600 funds (Small-Cap 600: S000030017, S000030018, S000030019)
and are included, since removing a label cannot make a false claim.

**Fix.** Participating series now resolve to UNRESOLVED from their participation date,
pinned by `tests/test_voting_choice_attribution.py`. Release v2026-11-30 (doi:10.5281/zenodo.24702836) carries the
corrected keys; published Zenodo files are not changed.

## 2026-11-24: COVERAGE.json undercounted policy versions

**What was wrong.** In release 2026-11-23 (doi:10.5281/zenodo.24486060),
`COVERAGE.json` (and the coverage table in the datasheet built from it) gave a
`policy_versions` figure per institution that was too low for three institutions.
The coverage count treated two archived policy labels of one institution as one
version when their text was identical; `facts/policy_versions.csv` keeps one row per
(label, text), as documented. Per-institution figures summed to 431 in
`COVERAGE.json` against 441 rows in the file.

| Institution | `COVERAGE.json` | rows in `facts/policy_versions.csv` |
|---|--:|--:|
| Lazard | 13 | 14 |
| New York Life | 17 | 21 |
| Parnassus | 7 | 12 |

**Effect.** `facts/policy_versions.csv` itself was correct and complete; only the
coverage figure for those three institutions was low. `policies_self_dated`
used the same counting key and may be understated for the same reason; it was
not re-checked per institution. No other file is affected.

**Fix.** Coverage now counts over the same key as the shipped file (label and
text), pinned by a test that compares it with the shipped rows. The next release
carries the corrected figures; published Zenodo files are not changed.
First corrected in published version 2026-11-29 (doi:10.5281/zenodo.24657219), because the 2026-11-27 build was never published.

## 2026-11-19: votes restated by an N-PX/A shipped twice

**What was wrong.** When a fund files an amended N-PX (N-PX/A) that restates
votes with different share counts, the original line and the amended line are
not exact duplicates, so both stayed live and both shipped. Duplicate marking
only collapsed identical lines. Found while adding First Trust, whose 2026
N-PX/A for four trusts restated 56,840 lines (never published).

**Which releases, how many lines** (shipped vote `id`s matched against the
ledger's flags after re-running the marking with the fix):

| Release | DOI | Shipped votes | Superseded lines | Share | By institution |
|---|---|--:|--:|--:|---|
| 2026-11-18.3 | 10.5281/zenodo.24353272 | 20,022,329 | 290 | 0.001% | Morgan Stanley 290 |
| 2026-11-19 | 10.5281/zenodo.24357331 | 20,663,049 | 290 | 0.001% | Morgan Stanley 290 |
| 2026-11-19.2 | 10.5281/zenodo.24376068 | 23,395,801 | 290 | 0.001% | Morgan Stanley 290 |

Releases before 2026-11-18.3 are unaffected (re-checked: their only marked lines
are the ones in the 2026-11-18 correction below).

**Effect.** The 290 lines are votes of one Morgan Stanley ETF registrant (CIK
1676326) for the 2025 season, as filed on 2025-08-11; its N-PX/A of 2025-12-09
restated them and is also shipped, so those votes are counted twice (0.09% of
Morgan Stanley's shipped lines). No other institution is affected.

**Fix.** Duplicate marking now also marks a line when a later N-PX/A of the same
filer and period carries the same ballot item (issuer, CUSIP, meeting, proposal,
series); the latest amendment wins, an amendment that only adds records leaves
the original's other lines alone, and two original N-PX are never collapsed
(`tests/test_amendment_supersession.py`). Fixed in release 2026-11-20
(doi:10.5281/zenodo.24384338): none of its shipped votes is a marked duplicate or a
superseded line. A correction note was added to the description of each affected
Zenodo version on 2026-11-20.

## 2026-11-18: duplicate vote lines shipped as distinct votes

**What was wrong.** N-PX filings repeat some vote records (the same vote once per
share class, or the same series in two exhibits). The ledger marks these
`is_duplicate = 1` and every release excludes them. When new fund registrants
were added, their votes were ingested but the duplicate marking was not re-run
before the release was built, and the release step did not check for that. The
repeated lines of those registrants therefore shipped in `votes` as if they were
separate votes.

**Which releases, how many lines** (counted by matching each shipped vote `id`
against the ledger's duplicate flags after a full re-run of the marking):

| Release | DOI | Shipped votes | Duplicate lines | Share | By institution |
|---|---|--:|--:|--:|---|
| 2026-11-17 | 10.5281/zenodo.24321607 | 9,684,226 | 0 | 0.00% | none |
| 2026-11-17.2 | 10.5281/zenodo.24324314 | 12,674,571 | 87,093 | 0.69% | Dimensional 86,432; Capital Group 661 |
| 2026-11-17.3 | 10.5281/zenodo.24326076 | 15,206,245 | 97,514 | 0.64% | Dimensional 86,432; Fidelity 9,489; Wellington 867; Capital Group 726 |
| 2026-11-18 | 10.5281/zenodo.24329615 | 16,742,083 | 103,809 | 0.62% | Dimensional 86,432; Fidelity 9,489; Nuveen 4,310; Parametric 1,481; Wellington 867; Capital Group 726; Columbia 504 |
| 2026-11-18.2 | 10.5281/zenodo.24339801 | 17,267,886 | 106,362 | 0.62% | Dimensional 88,970; Fidelity 9,489; Nuveen 4,310; Parametric 1,481; Wellington 867; Capital Group 726; Columbia 519 |

**Effect.** Line counts and share sums for the institutions named above are
overstated in those releases (for Dimensional by about 3%). The derived decision
tables count each decision once, so their row counts are largely unaffected, but
their share-weighted positions summed the repeated lines. Results for other
institutions are unaffected.

**Fix.** Ingesting votes now marks duplicates before it returns, and `glasshouse
release` and `glasshouse doctor` refuse to proceed when the duplicate flags do
not cover every vote line in the ledger. Fixed in release 2026-11-18.3
(doi:10.5281/zenodo.24353272): none of its shipped votes is a marked duplicate. A correction
note was added to the description of each affected Zenodo version on 2026-11-18.
