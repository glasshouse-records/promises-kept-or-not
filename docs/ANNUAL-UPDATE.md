# The yearly update

The data is frozen as of 2026-11-29. From now on the dataset gets one planned
update a year, run by one command:

```sh
scripts/annual.sh            # dry run (default): prints every command, runs nothing
scripts/annual.sh --run      # does it for real
```

Read the dry run first. Do not run it from a second terminal at the same time
as anything else that writes the ledger.

## When to run it

SEC Form N-PX covers July to June and is due by 31 August. Run it **after 31
August, and preferably after mid-September**, so late filers and amendments
(N-PX/A) are already in. Running early is not harmful, but you will have to
repeat it to catch the stragglers.

## What it does, and roughly how long

Each step writes `data/annual/<date>/NN-step.log` and prints one line: ok,
FAILED or SKIPPED. It stops at the first FAILED.

| Step | What | Rough time |
|---|---|---|
| 01 | Gates pass; at least 40 GB free (`MIN_FREE_GB` changes it) | a few minutes |
| 02 | `ingest npx` for every registrant in `config/institutions.yaml`, one at a time, each under `lockf -k "$LOCK"` (default `data/.ledger.lock`) | hours; depends on how many filings are new (a 5-manager ingest in November took most of a day) |
| 03 | `dedupe` (mandatory after every ingest), then `integrity` | minutes |
| 04 | `engine build` | about 25 minutes (`data/engine-2026-11-2*.log`) |
| 05 | `screen all --save`, then `screen diff` | minutes |
| 06 | Accuracy audit: 600 random lines against their SEC filings; one that does not match stops the run | about an hour |
| 07 | `scripts/release_env.sh` (an environment with exactly the locked packages), `release --version <today>`, then checks `MANIFEST.sha256` | tens of minutes (the bundle is about 3 GB) |
| 08 | Prints the owner's checklist | instant |

The engine build must never overlap an ingest or a release. The script runs
them one after another, so only start it alone.

## When a step fails

1. Open the log named on the FAILED line. Read the last 30 lines.
2. Fix the cause in **code** (a source-medic job, with a test),
   never by editing the ledger by hand. Data changes only by re-running an ingester.
3. Re-run `scripts/annual.sh --run`. Ingests skip filings already stored, so a
   rerun is safe. Dedupe after any ingest is not optional.
4. Never push, upload or announce while any step is FAILED.

## A new coverage gap

If the update shows something missing (a registrant whose filings did not
parse, a series with no votes, a new filer), do **not** start an ingest spree.
Write it into `docs/KNOWN-GAPS.md`: what is missing, how many filings or rows,
and why it was not fixed now. It becomes a documented gap in the release, which
is honest and cheap. Fix it in a separate, tested change only if it is worth
it, and rerun the update afterwards.

## Share counts without their decimal point

The rule for this (`_lost_points` in `engine.py`) was made for twelve filings of 2024 and fits them exactly. In new filings it can
miss a damaged batch: one under 200 lines, one in which no count reaches a billion, or one cut into short pieces by small split
votes. It could also shrink 200 or more true round millions in a row, if one of them is a billion. After an ingest, look at
`lost_point_batches` in the index's `meta` table: open each filing that is new there and compare a few lines with the original.

## After the script

Do the owner's checklist it prints (Zenodo new version, the files to upload,
the description, the DOI references in the docs). That part is yours; nothing
in the script publishes.
