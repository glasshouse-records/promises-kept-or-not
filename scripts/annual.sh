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

screens() {
  do_cmd $GH screen all --save || return 1
  do_cmd $GH screen diff
}

audit() {      # every line on its own: a sampled vote that does not match its filing stops the release
  local dir=data/audit/$DATE seed=${DATE//-/}
  do_cmd $PY -m glasshouse.audit sample --seed "$seed" --out "$dir" || return 1
  do_cmd $PY -m glasshouse.audit check --dir "$dir" || return 1
  do_cmd $PY -m glasshouse.audit summary --dir "$dir" --release "$VERSION"
}

release() {
  # Its own environment with exactly the locked packages: the release refuses any other.
  do_cmd scripts/release_env.sh || return 1
  do_cmd .venv-release/bin/glasshouse release --version "$VERSION" || return 1
  if [ "$MODE" = dry ]; then echo "  + (cd data/releases/v$VERSION && shasum -a 256 -c MANIFEST.sha256)"; return 0; fi
  (cd "data/releases/v$VERSION" && shasum -a 256 -c MANIFEST.sha256) >>"$LOG" 2>&1
}

checklist() {
  cat <<TXT
OWNER'S CHECKLIST (nothing below runs by itself)
 1. Work through QA_BEFORE_RELEASE.md. Publish nothing before it is done.
 2. Copy data/audit/$DATE/ACCURACY.md to docs/ACCURACY.md after reading it.
 3. Update "version" in .zenodo.json to $VERSION.
 4. Zenodo: open the existing record, choose "New version" (same concept DOI). Take the description
    from .zenodo.json and remove the previous version's files from the draft.
 5. Make the upload folder: in data/releases,
      mkdir upload-$VERSION && TZ=UTC zip -qrX upload-$VERSION/glasshouse-v$VERSION.zip v$VERSION -x '*.DS_Store'
    (TZ=UTC and -X keep this computer's time zone and user number out of the file)
      cp v$VERSION/{MANIFEST.sha256,README.md,DATASHEET.md,COVERAGE.json} upload-$VERSION/
      (cd upload-$VERSION && shasum -a 256 glasshouse-v$VERSION.zip > glasshouse-v$VERSION.zip.sha256)
    Upload those 6 files and publish.
 6. With the new DOI: README.md, CITATION.cff, docs/CORRECTIONS.md, .zenodo.json
    (grep -rn 'zenodo' README.md docs .zenodo.json), and the hash of the published MANIFEST.sha256 in
    config/published_releases.yaml.
 7. The search page: docs/PUBLISHING.md, "Each time you publish a new version", step 5.
TXT
}

echo "annual update $DATE (mode: $MODE, lock: $LOCK)"
step 01 preflight preflight
step 02 ingest-npx ingest
step 03 dedupe-integrity dedupe_integrity
step 04 engine-build engine
step 05 screens screens
step 06 audit audit
step 07 release release
[ "$MODE" = dry ] && echo "[08 checklist]"
checklist
[ "$MODE" = run ] && echo "08 checklist: ok"
exit 0
