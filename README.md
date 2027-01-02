# Glasshouse

Glasshouse is a dataset. It puts public records side by side: what large asset managers
wrote in their proxy-voting policies, how their US funds voted (SEC form N-PX), what they held,
and enforcement actions from two official lists. Every vote, holding, policy capture and enforcement
action traces to its source and the date it was fetched, directly or through its filing
(`votes.accession` → `filings.accession`). It records
votes, texts and dates. It makes no claim about why anyone voted or wrote anything.

> **Use version 2027-01-02 or a later one.** Every version up to and including 2026-12-05
> contains known errors: most of `enforcement_actions` is withdrawn (some entries were false),
> some shareholder proposals are counted for the wrong side of a theme, and a few filings were
> read wrongly. [docs/CORRECTIONS.md](docs/CORRECTIONS.md) lists each one with its size. Their files were
> closed to downloads on Zenodo on 2026-12-26. Version 2027-01-02 corrects them. AI reviewers checked samples
> of it against the original filings; no person has reviewed it. What it still lacks: [docs/KNOWN-GAPS.md](docs/KNOWN-GAPS.md).

Latest published version: 2027-01-02,
[doi:10.5281/zenodo.25904995](https://doi.org/10.5281/zenodo.25904995)
(all versions: [10.5281/zenodo.24321606](https://doi.org/10.5281/zenodo.24321606)).
Browser explorer: offline since 2026-12-26; not yet rebuilt from the corrected version.
Code: <https://github.com/glasshouse-records/promises-kept-or-not>.

The project was built with AI agents. The votes, dates, texts and amounts in the dataset are read
from the filings and documents by ordinary programs, not written by an AI. One layer is a
judgement: the rules saying which adviser casts which votes (`voting_advisers`) were worked out by
AI agents from the filings they cite.

## What is in it

Counts belong to a version: see its `DATASHEET.md` and `COVERAGE.json`.

| Layer | Table(s) | What it holds |
|---|---|---|
| Archived policy versions | `commitments`, `policy_versions` | Captures of the managers' proxy-voting documents (our own, the Wayback Machine's, and texts printed in fund SAIs on EDGAR): dates, links, hashes. No policy text except short quotes that show which market or which voter a document covers. There are gaps between captures. |
| Proxy votes | `votes`, `fund_series`, `voting_advisers`, `voting_scope_notes` | Votes of US-registered funds from N-PX, July 2022 to June 2026. The first season (2022-23) comes from text filings, is incomplete, has no share counts (`legacy_format` is set) and must not be compared with later seasons. |
| Derived decisions | `proposal_decisions`, `director_decisions`, `pay_decisions` | One row per manager, adviser, security and wording of a ballot item: shareholder proposals, director elections, say-on-pay. Built from `votes` by `glasshouse engine build`. |
| Holdings | `holdings` | From 13-F filings of single legal filers, not whole firms, and from two N-PORT filings of single funds; mostly one quarter (2026-03-31). Shares, options, notes and other instruments are lines of their own: read `filings.form_type`, `title_class`, `put_call` and `shares_type` (some filers write SH for notes) before adding anything up. |
| Enforcement actions | `enforcement_actions` | Only two official lists: the Federal Reserve's enforcement actions, most of them supervisory orders without a fine, and EPA's concluded cases against listed fossil-fuel companies. Organisations only, no people. An action is not a criminal conviction. **Not true of the versions published so far, see above.** |

Who is covered: run `glasshouse ask coverage`, or read the coverage table in the version's
`DATASHEET.md`. What is missing, manager by manager: [docs/KNOWN-GAPS.md](docs/KNOWN-GAPS.md).
No data about a manager is not a clean record.

## Five things to know before comparing a policy with votes

**1. Votes belong to the adviser that cast them, not to the brand.** One manager
can have funds voted by different advisers under different policies. Group by
`adviser_key` (a column of `proposal_decisions`, `director_decisions` and `votes`;
`voting_advisers` holds the rules it is resolved from). A figure that pools two advisers
describes no one's policy. `UNRESOLVED`, `EXTERNAL`, `UNDATED` and `unlabelled` are never
comparable with any policy.

**2. A policy version speaks only for votes cast by the same adviser while it
was the archived version, and the archive has gaps.** Check `policy_in_force`
before pairing. Example: UBS has two archived versions. The 2026 text was
written 2026-05-15 and first captured 2026-11-17, after every vote on file (the
last meeting is 2026-06-30). Votes in 2026 are compared with the 2024 text, or
not at all. Vanguard's US policy has four captures before 2026-01-12 (2022-01-17,
2023-01-28, 2024-03-03, 2025-02-09), then one text for each of its two advisers.

**3. N-PX never says why, and filers code withheld votes differently.** A
withheld director vote may be filed as WITHHOLD or as ABSTAIN. N-PX does not
define the choice, and a change of filing agent changes it. Compare
`not_supported` (against plus abstain), not `opposed`.

**4. A title can hide what a proposal wanted.** "Civil Rights Audit" has been used by
both sides. Where the managers that usually support a theme did not support an item, its
direction counts as unclear (`oppositional = 1` in `proposal_decisions`) and it is left out of
every rate. Read the proposal in the company's proxy statement before you conclude anything.

**5. A "shareholder proposal" is any item the filer marked as one.** In China, Italy and Brazil these
are mostly routine items, such as directors named by a controlling shareholder, and filers mark them
differently from year to year. Never quote a support rate over all shareholder proposals: use one theme,
or `isin_country` = 'US'.

Also: `isin_country` is the country that issued the ISIN, not where the
company runs. Never sum `shares_voted` without `is_duplicate = 0` (the release
`votes` table already applies it).

## Quickstart A: the release bundle (about ten minutes)

Download `glasshouse-v2027-01-02.zip` from Zenodo
([doi:10.5281/zenodo.25904995](https://doi.org/10.5281/zenodo.25904995)) and unpack it in `data/releases`. Nothing
here assumes any library is installed. Check the files with the shell alone:

```sh
cd data/releases/v2027-01-02
shasum -a 256 --quiet -c MANIFEST.sha256 && echo "every file is OK"   # Linux: sha256sum --quiet -c ...
```

The manifest covers every file except itself and nothing signs it
(`DATASHEET.md`, Integrity). `DATASHEET.md` also defines every column, every code
(`how_voted`, `position`, `vote_source`, `adviser_key` values) and the joins.
Then pick one way to read the Parquet files:

```sh
pip install duckdb pyarrow        # SQL; or: pip install pandas pyarrow
pip install pyarrow               # the pyarrow-only alternative below needs nothing else
```

Director decisions of one manager, by the adviser that voted, for example in the DuckDB shell:

```sql
SELECT coalesce(adviser_key, 'ALL (pooled)') AS adviser_key,
       count(*) AS items,
       round(100.0 * count(*) FILTER (position IN ('AGAINST','ABSTAIN'))
             / count(*) FILTER (position IN ('FOR','AGAINST','ABSTAIN')), 1) AS non_support_pct
FROM 'facts/director_decisions.parquet'
WHERE institution_id = 'vanguard' AND meeting_date >= '2026-01-01'
GROUP BY ROLLUP(adviser_key) ORDER BY items;
```

The ratio is non-support: (AGAINST + ABSTAIN) / (FOR + AGAINST + ABSTAIN). It leaves
`SPLIT` (at least 5% on another side than the rest: the manager's own funds voted differently, or some abstained) and `NONE` (no for, against or
abstain vote) out of both numerator and denominator, because counting them as
support or as opposition would state a position the manager did not take. They
are still in `items`. In pandas: `pd.read_parquet('facts/director_decisions.parquet')`.
`proposal_id` is stable from the 2026-11-28 engine on (a hash of the decision's
identity; read it as a string in JavaScript, it can exceed 2^53); `director_id` is
not stable across rebuilds. Cite `accession` and `source_url` as well.

## Quickstart B: the evidence engine

The engine reads the ledger (`data/glasshouse.db`, about 18 GB). A fresh clone
has no ledger. There are two ways to get one.

**Fast path: restore the ledger from the release bundle.** No network, no SEC
contact string. `glasshouse restore` checks every file against `MANIFEST.sha256`,
refuses a bundle that does not verify, refuses to overwrite a ledger that already
holds data, then writes the ledger with the code's own schema:

```sh
python3 -m venv .venv && . .venv/bin/activate
pip install -e ".[dev,release]"               # the release extra brings pyarrow, which restore needs
glasshouse restore data/releases/v<DATE>
glasshouse engine build
glasshouse ask director_record institution=vanguard adviser=VCM
```

What the restored ledger is and is not:

- It holds the bundle's rows only. Votes carry `is_duplicate = 0` because the bundle
  ships only kept rows. The as-filed duplicates, the `legacy_html` rows and the
  administrative lines with no vote (`how_voted` empty) are not in it, so items the full
  ledger lists with position `NONE` are absent.
- An index built from it is not quite the same as the bundle's own decision tables. Some proxy fights are known only from
  those administrative lines: for v2027-01-02 the index finds 60 of the 86 contested meetings, so about 590 director decisions
  appear that the bundle leaves out. VanEck's decisions lose their adviser key, and a few rows spell a company or an item
  differently. No decision with a vote is missing and none has another position (5.4 million compared). For proxy fights
  use the bundle's tables, and do not make a release from a restored ledger.
- **Policy text is not in the bundle.** The policy captures are restored with their
  URLs, hashes and Wayback timestamps, but the engine has no policy sentences:
  `policy_search` and `policy_diff` return nothing and say so. Re-fetch the public
  wording with `glasshouse ingest commitments --wayback`, then `glasshouse engine
  build` again.
- It is stamped as restored: `ingest_runs` holds one `restore:<bundle>:<hash>` row and
  `engine build` records `restored_from` in the engine's meta. It is not a live ingest
  and `glasshouse doctor` will not treat it as one.

**Slow path: ingest from SEC EDGAR.** This needs network access and a contact string
for SEC fair access. Use your own; the code does not hide who you are.

```sh
export GLASSHOUSE_CONTACT="your-name-and-your-own-email"   # sent in the User-Agent
glasshouse init-db                                          # 0.2 s; registers 67 institutions
glasshouse ingest npx --institution bnp_paribas --max-filings 1   # about 2 s, one small filing
glasshouse engine build                                     # 0.2 s on that tiny ledger
glasshouse ask tools                                        # every question the engine answers
```

A full ledger means many large downloads (N-PX exhibits are 65 to 124 MB each).
`ingest commitments --wayback` fetches the policy archive.

Run `glasshouse ask coverage` first. A real call (trimmed, reformatted):

```
$ glasshouse ask policy_versions institution=ubs
  commitment_id 45  captured 2024-06-11  authored 2024-01-31  via wayback
  commitment_id 82  captured 2026-11-17  authored 2026-05-15  via live
  caveat: authored 2026-05-15 but first captured 2026-11-17 (186 days later):
          votes between those dates are not covered by an archived text.
```

Every answer is JSON with `result` and `caveats`; read the caveats. A
multi-adviser manager queried without `adviser=` gets a POOLED ADVISERS warning.

## Stories

`glasshouse story` turns records into a short text about one manager's votes and policy. An AI
agent may only choose the records; the program writes every sentence from them, with the
source, the innocent explanations it could and could not rule out, and what speaks for the
firm. A second agent tries to refute it. Then the firm is asked for its answer. Nothing is
published by the program: a story counts as released only with the owner's own signature on that
exact text. No story has been released. See `src/glasshouse/story.py` and
[docs/RIGHT-OF-REPLY.md](docs/RIGHT-OF-REPLY.md).

## How trust is enforced

- Every ledger row has `source_url` and `retrieval_date`, or links by `accession` to a
  `filings` row that has them. Enforcement actions come from a closed list of official sources.
- N-PX as filed repeats vote lines. Lines flagged `is_duplicate` stay in the working
  ledger; the release keeps only the rest.
- No AI writes votes, dates or amounts. The adviser rules and the scope notes were worked out by AI agents
  from the filings they cite. Free public sources only; blocked ones are documented, not
  bypassed.
- A release is refused if the record is damaged, a table is empty, the index is out of date, or
  a private text or a possible private person is in it.
- Checks before every commit: `scripts/gates.sh`. Known hard cases, with the right answer for
  each, are in `tests/known_cases.py`.
- Method: [METHODOLOGY.md](METHODOLOGY.md).

## What it cannot tell you

- Why a fund voted a way, or why a policy changed.
- What a manager as a whole did. These are votes of US-registered funds, and not of all of them. Separate
  accounts and non-US funds are absent, with one exception: UBS, BNP Paribas, Bank of America and part of Goldman
  Sachs are the firms' own reports, which hold only say-on-pay votes, for all their accounts
  (`filings.report_type`).
- What a policy said between captures. Capture dates mean "public by then".
- Anything about managers with no votes on file. Absence of data is not a clean record.
- `management_recommendation`, and `mgmt_rec` made from it, is as filed (worked out from the filing's own columns in some 2022-23
  reports) and known to be unreliable. Theme tags are
  lexical (word matching): leads, not classifications.
- Whether an enforcement action against a company says anything about the funds that hold its shares.

## Status, citing, corrections, licence

Cite the version you used:

> Glasshouse (2027). *Glasshouse: what large asset managers say in their voting policies,
> and how their US funds voted*, version 2027-01-02 [Data set]. Zenodo.
> https://doi.org/10.5281/zenodo.25904995

(Every version up to and including 2026-12-05 is withdrawn.)

To refer to the dataset in general (every version), use
https://doi.org/10.5281/zenodo.24321606. The bundle's `DATASHEET.md` records the
code commit that built it. Metadata: `CITATION.cff`. Steps for a new version:
[docs/PUBLISHING.md](docs/PUBLISHING.md).

Corrections: use the "Report a data error" form at
<https://github.com/glasshouse-records/promises-kept-or-not/issues/new/choose>; it asks for
the release, the table and row, and the primary-source link. Confirmed errors are listed, with
their size, in [docs/CORRECTIONS.md](docs/CORRECTIONS.md) and corrected in a new version.

Leads, not findings: any say-versus-do gap you derive is a lead. Check the proposal
text, the adviser, and the policy in force on the meeting date first.

Licence: code MIT (`LICENSE`). Data: CC-BY-4.0 for our own selection and arrangement (declared in
`datapackage.json` and `CITATION.cff`). The words of the filings and the CUSIP and ISIN numbers in them belong to others;
this licence gives no rights in those.
