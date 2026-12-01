#!/bin/bash
# The yearly update, in order, stopping at the first failure.
#   scripts/annual.sh            dry run (default): prints every command, runs nothing
#   scripts/annual.sh --dry-run  same
#   scripts/annual.sh --run      executes
# Plain-language guide: docs/ANNUAL-UPDATE.md
set -euo pipefail
cd "$(dirname "$0")/.."
ROOT=$(pwd)
MODE=dry
case "${1:-}" in
  ""|--dry-run) MODE=dry ;;
  --run) MODE=run ;;
  *) echo "usage: scripts/annual.sh [--dry-run|--run]" >&2; exit 2 ;;
esac
GH=.venv/bin/glasshouse
PY=.venv/bin/python
[ -x "$PY" ] || PY=${PYTHON:-python3}   # CI has no .venv
LOCK=${LOCK:-data/.ledger.lock}      # every ledger write goes through lockf -k "$LOCK"
MIN_FREE_GB=${MIN_FREE_GB:-40}
DATE=$(date +%F)
VERSION=$DATE
OUT=data/annual/$DATE
LOG=/dev/null
FAILED_DRAFTS=""

# Print (dry) or execute (run) one command; in run mode its output goes to the step log.
do_cmd() {
  if [ "$MODE" = dry ]; then echo "  + $*"; return 0; fi
  echo "+ $*" >>"$LOG"
  "$@" >>"$LOG" 2>&1
}
locked() { do_cmd lockf -k "$LOCK" "$@"; }

step() {  # step NN name function
  local nn=$1 name=$2 fn=$3
  if [ "$MODE" = run ]; then mkdir -p "$OUT"; LOG=$OUT/$nn-$name.log; : >"$LOG"; else LOG=/dev/null; echo "[$nn $name]"; fi
  local rc=0
  if "$fn"; then rc=0; else rc=$?; fi
  if [ "$MODE" = dry ]; then return 0; fi
  if [ "$rc" = 99 ]; then echo "$nn $name: SKIPPED ($(tail -1 "$LOG"))"; return 0; fi
  if [ "$rc" != 0 ]; then echo "$nn $name: FAILED (log: $LOG)"; exit 1; fi
  echo "$nn $name: ok"
}

preflight() {
  do_cmd scripts/gates.sh || return 1
  if [ "$MODE" = dry ]; then echo "  + df check: at least ${MIN_FREE_GB} GB free"; return 0; fi
  local free_gb
  free_gb=$(( $(df -k . | awk 'NR==2{print $4}') / 1048576 ))
  echo "free disk: ${free_gb} GB (need ${MIN_FREE_GB})" >>"$LOG"
  [ "$free_gb" -ge "$MIN_FREE_GB" ]
}

ingest() {
  local keys k
  keys=$($PY -c "import yaml;print('\n'.join(yaml.safe_load(open('config/institutions.yaml'))['institutions']))")
  [ -n "$keys" ] || { echo "no institutions read from config/institutions.yaml ($PY)" >&2; exit 1; }
  for k in $keys; do
    locked $GH ingest npx --institution "$k" || return 1
  done
}

dedupe_integrity() {
  locked $GH dedupe || return 1
  do_cmd $GH integrity
}

engine() { do_cmd $GH engine build; }

current_drafts() {  # highest -vN per slug in data/desk/*.json, minus *.report.json and superseded/
  $PY - <<'PY'
import glob, os, re
best = {}
for p in glob.glob("data/desk/*.json"):
    b = os.path.basename(p)[:-5]
    if b.endswith(".report"):
        continue
    m = re.match(r"(.+)-v(\d+)$", b)
    slug, n = (m.group(1), int(m.group(2))) if m else (b, 1)
    if slug not in best or n > best[slug][0]:
        best[slug] = (n, p)
for slug in sorted(best):
    print(best[slug][1])
PY
}

desk() {
  local d drafts
  drafts=$(current_drafts)
  if [ -z "$drafts" ]; then echo "  + $GH desk verify: no drafts in data/desk, nothing to verify"; return 0; fi
  for d in $drafts; do
    if [ "$MODE" = dry ]; then echo "  + $GH desk verify $d   (failure is listed, run continues)"; continue; fi
    if ! do_cmd $GH desk verify "$d"; then FAILED_DRAFTS="$FAILED_DRAFTS $d"; echo "DRAFT FAILED: $d" >>"$LOG"; fi
  done
  if [ -n "$FAILED_DRAFTS" ]; then echo "drafts failing verification (re-cite later):"; for d in $FAILED_DRAFTS; do echo "  $d"; done; fi
  return 0
}

screens() {
  do_cmd $GH screen all --save || return 1
  do_cmd $GH screen diff
}

audit() {
  if [ "$MODE" = dry ]; then echo "  + $PY -m glasshouse.audit sample/check/summary   (only if the module exists, else SKIPPED)"; return 0; fi
  if ! $PY -c "import importlib.util,sys;sys.exit(0 if importlib.util.find_spec('glasshouse.audit') else 1)"; then
    echo "glasshouse.audit module not present" >>"$LOG"; return 99
  fi
  do_cmd $PY -m glasshouse.audit sample
  do_cmd $PY -m glasshouse.audit check
  do_cmd $PY -m glasshouse.audit summary
}

release() {
  do_cmd $GH release --version "$VERSION" || return 1
  if [ "$MODE" = dry ]; then echo "  + (cd data/releases/v$VERSION && shasum -a 256 -c MANIFEST.sha256)"; return 0; fi
  (cd "data/releases/v$VERSION" && shasum -a 256 -c MANIFEST.sha256) >>"$LOG" 2>&1
}

checklist() {
  cat <<TXT
OWNER'S CHECKLIST (nothing below runs by itself)
 1. Zenodo: open the existing record, choose "New version" (same concept DOI).
 2. Make the upload folder (as for 2026-11-29): in data/releases,
      mkdir upload-$VERSION && zip -qr upload-$VERSION/glasshouse-v$VERSION.zip v$VERSION
      cp v$VERSION/{MANIFEST.sha256,README.md,DATASHEET.md,COVERAGE.json} upload-$VERSION/
      (cd upload-$VERSION && shasum -a 256 glasshouse-v$VERSION.zip > glasshouse-v$VERSION.zip.sha256)
    Upload those 6 files; remove the previous version's imported files from the draft.
 3. Update the description from .zenodo.json (version $VERSION, new coverage figures).
 4. After the new DOI exists, update DOI references in: README.md, .zenodo.json,
    docs/PUBLISHING.md, docs/GO-LIVE.md, docs/HANDOVER.md, docs/DATA-PAPER.md,
    docs/CORRECTIONS.md (grep -rn 'zenodo' README.md docs .zenodo.json).
 5. Review the screen diff and any failing desk drafts before telling anyone.
TXT
}

echo "annual update $DATE (mode: $MODE, lock: $LOCK)"
step 01 preflight preflight
step 02 ingest-npx ingest
step 03 dedupe-integrity dedupe_integrity
step 04 engine-build engine
step 05 desk-verify desk
step 06 screens screens
step 07 audit audit
step 08 release release
[ "$MODE" = dry ] && echo "[09 checklist]"
checklist
[ "$MODE" = run ] && echo "09 checklist: ok"
exit 0
