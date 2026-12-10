# How work gets done here (orchestrator + workers)

One session **orchestrates**: it reads [ROADMAP.md](ROADMAP.md), takes the top
open item, hands it to the cheapest worker that can do it properly, checks the
result, and ticks the item. The aim is to spend expensive model time only on
judgment.

## The rule: cheapest tier that can do it right

| Tier | Who | Cost | Use for |
|---|---|---|---|
| 0 | **Scripts** — `scripts/gates.sh`, `scripts/routine.sh`, the `glasshouse` CLI | none | Anything whose steps are already known: gates, daily policy capture, enforcement refresh, engine rebuild, integrity, doctor |
| 1 | **`clerk`** (Haiku) | lowest | Running tier-0 commands and reporting back in a few lines, so long output never reaches the orchestrator |
| 2 | **`builder`**, **`source-medic`** (Sonnet) | medium | One specified code change with its test; repairing a broken ingester or a moved URL |
| 3 | **`investigative-journalist`**, **`glasshouse-reviewer`** (Opus) | high | Investigations; the skeptical review before a non-trivial diff is called done |
| 4 | **The orchestrator** (the session's own model) | highest | Deciding what to do next, design choices, writing a worker's brief, judging its result |

Agent definitions live in `.claude/agents/`; the `model:` line in each sets its tier.

## Routing

- A command with a known answer shape → run the script directly, or `clerk`
  if the output would be long.
- "Build X, in file Y, proven by test Z" → `builder`.
- A source that stopped working → `source-medic`, with the failing log lines.
- "What does the record show about …" → `investigative-journalist`. Its draft
  counts only when `glasshouse desk verify` says VERIFIED.
- A diff that touches the ledger schema, the engine build, the verifier, or
  anything that publishes → `glasshouse-reviewer` before commit.
- An unclear design, or two workers disagreeing → the orchestrator decides.

## A worker's brief must contain

The goal in one sentence, the exact files or commands, what "done" looks like
(the test, or the report format), what not to touch, and a word limit for the
report. A worker starts with no memory of the session, so the brief is all it has.

## What no tier may do without the owner's explicit yes

Push to a remote, publish or upload anything, create an account, send or
contact anyone, decide a pending finding, or hand-edit ledger data. These are
listed under "Owner only" in the roadmap and wait there.

## Standing chores

`scripts/routine.sh` once a day: captures every tracked policy page, refreshes
enforcement sources, runs integrity and doctor. It prints one line when all is
well. It exits 1 with the problem lines when a page failed to capture or a
source went stale — that output is the brief for `source-medic`. A line saying
`NEW VERSION` is a policy that changed: that is a lead for the journalist.

After every `glasshouse engine build` that follows an ingest or a release, run `glasshouse screen all --save` and then `glasshouse screen diff`: the NEW, GONE and CHANGED screen candidates since the previous snapshot (`data/screens/`) are the leads to look at; a candidate that merely moved rank is not listed.

## Continuing in a fresh session

Type `/next`. It reads the roadmap and carries on from the top open item, so a
new session does not need the history of the old one.

## Mutation testing (local, never CI)

Do the tests notice when the code is wrong? `scripts/mutate.sh <module|preset>`
mutates one module (mutmut 3.6, from its own `.venv-mutate`, in a scratch copy of
the tree) and prints the surviving mutants; `--show <name>` prints one. Run it
after changing a target, and kill every real survivor with a test (red against
the mutant first). The targets are the code that decides what a vote or holding
is and whether it is counted once:

| target | command | 2026-12-04: before → after (killed / survived / untested) |
|---|---|---|
| dedupe (`ledger.dedupe_votes`, `_supersede_amended`, `duplicate_flags_stale`, `dedupe_enforcement`) | `scripts/mutate.sh dedupe` | 162/33/0 → 172/23/0 |
| N-PX parser + ingest | `scripts/mutate.sh ingest/npx` | 680/516/83 → 765/480/56 (parsers: all real gaps killed; see below) |
| 13-F | `scripts/mutate.sh ingest/thirteenf` | 79/66/135 → 243/37/0 |
| N-PORT | `scripts/mutate.sh ingest/nport` | 84/36/104 → 188/36/0 |
| entity matcher | `scripts/mutate.sh entities` | 97/21/156 → 236/38/0 |
| engine rates and identity keys | `scripts/mutate.sh engine-rates` | 380/94/0 → 439/33/0 |
| concern index | `scripts/mutate.sh scoring` | 78/44/21 → 137/6/0 |

**What was real.** The tests pinned bounds and orderings, not values: blank or
garbled share counts that a mutant turned into 1.0, unasserted fields (ISIN,
meeting date, vote source, put/call, voting authority), the cover page's period
and reporting person, exhibit selection, `max_tables`, the 5,000-row insert
batch, scoped dedupe over 2+ CIKs, supersession when the later amendment's lines
are read first, `entities.resolve`/`best_match` (no tests at all), the merge-key
boundaries, the target's own firm in the peer median, and the concern-index
breakdown. New tests: `tests/test_engine_rates.py`, `tests/test_mutation_gaps.py`,
and additions to the parser, dedupe, entities and property tests.

**One bug.** `position_from_shares` called a minority of exactly 5% FOR or AGAINST;
METHODOLOGY.md says a minority of "at least 5%" is SPLIT. Fixed, with a regression
test. Positions change only for proposals at exactly the boundary, and only after the
next `glasshouse engine build`.

**Fixed afterwards (2026-12-10), each from a failing test first.** Triage turned up
three more faults that no mutant could prove on its own:
- 13-F: an XML comment or processing instruction inside an `<infoTable>` crashed the
  parser (`etree.QName` on a non-element), aborting the filer's whole 13-F ingest.
  Non-element nodes are now skipped, as the N-PX and N-PORT parsers already did.
- 13-F: a failed directory listing or download raised out of `ingest_13f`, so the
  run's later filings were never tried, and the filing row was written before the
  download. Now a failure is logged, counted as skipped, writes nothing, and is
  retried on the next run (as N-PORT does).
- `entities.resolve`: two candidates with the same best fuzzy score resolved to the
  first in table order, and every candidate over the threshold was logged as
  accepted. A tie is now an ambiguity: no join, and only the chosen candidate is
  logged accepted. The matcher gives every token-containment match the same 0.85, so
  ties are common. `resolve` has no production caller today; `best_match` (also
  unused) still takes the first of a tie.

**Closed 2026-12-10:** the parsers use lxml `recover=True`, which silently deletes
text at a bare `&` ("AT&T INC" gives "AT INC"). The N-PX, N-PORT and 13-F parsers
now pass every file through `ingest/xmlsafe.py` first, which rewrites each `&` that
starts no XML entity to `&amp;` in a sibling copy and logs the repair, so the filed
text survives. A strict parse with a recover fallback was rejected: rows already
streamed before the error would be yielded twice. Checked against the ledger: no
XML-sourced issuer name shows the fingerprint, so no published value changes.

**What survives, and why it is accepted (equivalent mutants).**
- SQL keyword/identifier case (`select` vs `SELECT`), SQLite function-name case,
  and `sqlite3.Row` key case: SQLite and `Row` are case-insensitive.
- `'XX,XX'.join('?' * n)` when the test passes one CIK; sentinel `-1` vs `-2`
  below every rank; `lstrip("XX0XX")` on digit-only CIKs; `"XXXX"` defaults that
  can never equal a real element name or key.
- lxml `iterparse` arguments that equal the defaults (`events`), `huge_tree`
  (only matters past 10 MB text nodes), the sibling-deletion memory hygiene, and
  cache directory names.
- Engine: tie-breaking order of equal scores, `_tally` sort key (bases are never
  None), `_series_position`'s abstain count (ABSTAIN and NONE both map to OTHER),
  `_peer_median`'s per-entity guard (the firm-level exclusion already covers it),
  and the wording of caveat strings.
- `ingest_npx` orchestration (~380): log arguments, stats counters on skip paths,
  and the legacy-format dispatch, which tests check only by grepping the source.
  This is the largest untested surface left; see follow-ups.

Mutation testing cannot see a dropped `AND is_duplicate = 0` inside SQL text (it
only wraps whole strings); `tests/test_invariants.py` guards that statically.
