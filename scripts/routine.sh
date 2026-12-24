#!/bin/sh
# The standing chores, with no model in the loop: capture every tracked policy
# page (the one artefact that cannot be back-filled once a page changes),
# refresh the Federal Reserve's enforcement list, then ask the
# doctor what is wrong. Prints only what needs attention. Exit 0 = nothing to
# do; exit 1 = a human or the source-medic agent should look at the output;
# exit 3 = skipped because another Glasshouse job was writing.
cd "$(dirname "$0")/.." || exit 2
# Never write beside another writer (an engine build, release or ingest holds the
# ledger). Checked here, not by the caller, so the scheduled task runs ONE command.
busy=$(ps -Aww -o command | grep -E "glasshouse (engine build|release|ingest)" | grep -v grep)
if [ -n "$busy" ]; then
  echo "skipped: another Glasshouse job was running: $(echo "$busy" | head -1 | cut -c1-160)"
  if [ -d data/routine ] && [ -z "$(find data/routine -name '*.log' -mtime -2)" ]; then
    echo "nothing has been captured for two days: is that job stuck?"; exit 1
  fi
  exit 3
fi
log=data/routine/$(date +%F-%H%M%S).log   # one log per run: a 2nd run the same day must not re-report the 1st run's news
mkdir -p data/routine
: >"$log.errors"
step() { echo "== $*" >>"$log"; "$@" >>"$log" 2>&1 || echo "step failed: $*" >>"$log.errors"; }
step .venv/bin/glasshouse ingest commitments
step .venv/bin/glasshouse ingest enforcement --source fed
step .venv/bin/glasshouse integrity
# A backup on this disk at least every two weeks (the doctor asks for one on another device).
[ -n "$(find data/backups -name 'SHA256SUMS-*' -mtime -13 2>/dev/null)" ] || step bash scripts/backup.sh
# The doctor exits non-zero when it finds errors, so its exit code cannot tell
# "found problems" from "crashed". A run that printed no verdict line crashed.
doc=$(.venv/bin/glasshouse doctor 2>&1)
echo "$doc" | grep -qE "\[(ok |ERR|WRN)\]" || echo "doctor produced no report (crashed?): $(echo "$doc" | tail -1)" >>"$log.errors"
echo "$doc" | grep -E "\[ERR\]" >>"$log.errors"
# a source past its freshness budget; an edition a person has to look at
echo "$doc" | grep -E "\[WRN\] (source|needs-review):" >>"$log.errors"
grep -E "withdrawn by the source" "$log" >>"$log.errors"
# A changed policy is news; a capture that failed today is a hole in the one
# record that cannot be back-filled. Both are surfaced, each once.
grep -E "^  .*NEW VERSION" "$log" | sort -u
grep -E "WARNING glasshouse.ingest.commitments" "$log" | sed 's/^WARNING glasshouse.ingest.commitments: /capture problem: /' | cut -c1-200 | sort -u >>"$log.errors"
if [ -s "$log.errors" ]; then cat "$log.errors"; echo "log: $log"; exit 1; fi
echo "routine ok ($(date +%F)); log: $log"
