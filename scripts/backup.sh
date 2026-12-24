#!/usr/bin/env bash
# Back up what cannot be re-downloaded, verify it, and optionally copy it off
# this computer.
#
#   scripts/backup.sh                 # make + verify backups in data/backups/
#   scripts/backup.sh /Volumes/USB    # ...and copy them to another drive
#   scripts/backup.sh --files-removed [/Volumes/USB]   # you removed answers or stories on purpose
#
# What counts as irreplaceable:
#   - data/commitments/  the captured policy documents. A policy page that has
#                        since changed or disappeared cannot be fetched again,
#                        and releases publish only their hashes.
#   - the ledger's small tables: human review decisions and notes (findings,
#     triage), capture records, curated entities. Dumped as SQL.
#   - data/private/, desk/, outbox/, newsroom/, audit/: answers of firms, stories, signatures,
#     letters, judged samples. They are not encrypted in the backup: keep the drive as safe as
#     the computer.
# The big tables (votes, holdings, fund_series, filings, enforcement_actions)
# are re-downloadable from public sources and are left out on purpose: they are
# ~17 GB and a backup nobody can afford to copy is a backup that doesn't happen.
#
# Read-only on the ledger. Everything is written under a .part name, checked, and only then
# takes the place of an earlier backup of the same day: a failed run harms no good copy. The
# archives of answers and stories carry the time of day and are never replaced at all.
set -euo pipefail
umask 077

DATA="${GLASSHOUSE_DATA_DIR:-$(cd "$(dirname "$0")/.." && pwd)/data}"
removed=""; if [ "${1:-}" = "--files-removed" ]; then removed=yes; shift; fi
[ $# -le 1 ] || { echo "FAIL: write --files-removed first, then at most one drive" >&2; exit 1; }
DEST="${1:-}"
[ $# -eq 0 ] || [ -n "$DEST" ] || { echo "FAIL: the destination is empty" >&2; exit 1; }
DAY="$(date -u +%Y-%m-%d)"
OUT="$DATA/backups"
mkdir -p "$OUT"

ARCH="$OUT/commitments-$DAY.tgz"
DUMP="$OUT/ledger-irreplaceable-$DAY.sql.gz"
# A cleanly closed ledger has no -wal file, and sqlite3 -readonly cannot open it then.
DB="file:$DATA/glasshouse.db?mode=ro"
[ -s "$DATA/glasshouse.db-wal" ] || DB="$DB&immutable=1"
# (and the two logs that describe them: beside re-downloaded votes they would vouch for
# work that was never done on those)
BIG="'votes','holdings','fund_series','filings','enforcement_actions','dedupe_runs','ingest_runs'"

CHECK="$(mktemp -d)"; trap 'rm -rf "$CHECK" "$ARCH.part" "$DUMP.part" "${MINE:-none}.part"' EXIT

# Copy files to the other drive, whole or not at all. Says why it could not.
copy_off() {
  [ -d "$DEST" ] || { echo "FAIL: $DEST is not a directory (drive not mounted?)" >&2; return 1; }
  D="$DEST/glasshouse-backup"; mkdir -p "$D" 2>/dev/null || true
  for f in "$@"; do
    n="$(basename "$f")"
    if ! cp "$f" "$D/$n.part" 2>/dev/null || ! cmp -s "$f" "$D/$n.part"; then
      rm -f "$D/$n.part"
      echo "FAIL: copy at $D is not whole (drive full or read-only?); earlier backups there are untouched" >&2; return 1
    fi
  done
  for f in "$@"; do mv "$D/$(basename "$f").part" "$D/$(basename "$f")" || return 1; done
}

# 1. The answers of firms, and the stories with the owner's signatures: they exist only here. First of
# all, and on their own, so that no fault elsewhere costs them their backup. A folder may be a link to
# another disk: what is in it is saved. Whatever is missing or unreadable is named, compared with the
# newest whole archive here or on the drive, on every run until it is back or said to be removed.
files() { tar -tzf "$1" > "$CHECK/list" && { grep -v '/$' "$CHECK/list" || true; } | LC_ALL=C sort; }
wrong=""; drive=ok; MINE="$OUT/private-and-stories-$DAY-$(date -u +%H%M%S).tgz"
while [ -e "$MINE" ]; do sleep 1; MINE="$OUT/private-and-stories-$DAY-$(date -u +%H%M%S).tgz"; done
only=$(cd "$DATA" && for d in private desk outbox newsroom audit; do
  if [ -e "$d" ] || [ -L "$d" ]; then echo "$d"; fi; done)
: > "$CHECK/now"; : > "$CHECK/before"
if [ -n "$only" ]; then
  # shellcheck disable=SC2086
  COPYFILE_DISABLE=1 tar -chzf "$MINE.part" --exclude .DS_Store --exclude .localized --exclude '._*' \
    -C "$DATA" $only 2> "$CHECK/tar" || wrong=" not everything could be read or written: $(head -1 "$CHECK/tar");"
  # shellcheck disable=SC2086
  want=$(cd "$DATA" && find -L $only -type f ! -name .DS_Store ! -name .localized ! -name '._*' -print0 2>/dev/null |
         tr -cd '\0' | wc -c | tr -d ' ') || true
  files "$MINE.part" > "$CHECK/now" || true
  [ "$want" = "$(wc -l < "$CHECK/now" | tr -d ' ')" ] || wrong="$wrong the archive does not hold all files;"
  # shellcheck disable=SC2086
  gone=$(cd "$DATA" && find -L $only -type l 2>/dev/null | head -3 | tr '\n' ' ') || true
  [ -z "$gone" ] || wrong="$wrong these links lead nowhere: $gone;"
fi
for old in $(for f in "$OUT"/private-and-stories-*.tgz "${DEST:-$OUT}"/glasshouse-backup/private-and-stories-*.tgz; do
               [ ! -f "$f" ] || basename "$f"; done | sort -ru); do
  for f in "$OUT/$old" "${DEST:-$OUT}/glasshouse-backup/$old"; do
    [ -f "$f" ] || continue
    if files "$f" > "$CHECK/before" 2>/dev/null; then break 2; fi       # a damaged one: the next older
    : > "$CHECK/before"
  done
done
LC_ALL=C comm -13 "$CHECK/now" "$CHECK/before" > "$CHECK/lost"
if [ -s "$CHECK/lost" ] && [ -n "$removed" ]; then
  echo "noted as removed: $(tr '\n' ' ' < "$CHECK/lost")"
elif [ -s "$CHECK/lost" ] && [ -z "$wrong" ]; then
  wrong=" $(wc -l < "$CHECK/lost" | tr -d ' ') file(s) of the last backup are gone: $(head -20 "$CHECK/lost" | tr '\n' ' ');"
fi
if [ -n "$wrong" ]; then
  echo "FAIL: answers and stories:$wrong Is a disk full or not connected? Earlier archives stay as they are. If you" \
       "removed or renamed the files yourself, run this again with --files-removed" >&2
  whole="$MINE"; MINE="$OUT/INCOMPLETE-$(basename "$MINE")"; [ ! -e "$whole.part" ] || mv "$whole.part" "$MINE.part"
fi
if [ -s "$CHECK/now" ] || { [ -n "$removed" ] && [ -e "$MINE.part" ]; }; then
  mv "$MINE.part" "$MINE"
  [ -z "$DEST" ] || copy_off "$MINE" || drive=bad
else rm -f "$MINE.part"; MINE=""; fi

# 2. Policy archive.
for f in commitments glasshouse.db; do
  [ -e "$DATA/$f" ] || { echo "FAIL: $DATA/$f is not there. Answers and stories were saved; the policies and the ledger were not" >&2; exit 1; }
done
tar -chzf "$ARCH.part" -C "$DATA" commitments
want=$(find -L "$DATA/commitments" -type f | wc -l | tr -d ' ')
got=$(tar -tzf "$ARCH.part" | grep -vc '/$' || true)
[ "$want" = "$got" ] || { echo "FAIL: archive has $got files, expected $want" >&2; exit 1; }

# Every file the ledger names must be in the archive and say what the ledger says it said:
# unpacked again and compared by content. A count alone sees neither a lost nor a cut file.
tar -xzf "$ARCH.part" -C "$CHECK"
sqlite3 -separator '|' "$DB" "SELECT sha256, content_path FROM commitments WHERE content_path != ''" |
while IFS='|' read -r sha f; do echo "$sha  commitments/${f#*commitments/}"; done > "$CHECK/sums"
(cd "$CHECK" && shasum -a 256 -c sums 2>/dev/null | grep -v ': OK$' > bad) || true
rm -rf "$CHECK/commitments"

# 3. Irreplaceable ledger tables, verified by restoring into a scratch db.
tables=$(sqlite3 "$DB" \
  "SELECT name FROM sqlite_master WHERE type='table' AND name NOT IN ($BIG) AND name NOT LIKE 'sqlite_%'")
# shellcheck disable=SC2086
sqlite3 "$DB" ".dump $(echo $tables)" | gzip -9 > "$DUMP.part"
gunzip -c "$DUMP.part" | sqlite3 "$CHECK/r.db"
for t in $tables; do
  a=$(sqlite3 "$DB" "SELECT count(*) FROM \"$t\"")
  b=$(sqlite3 "$CHECK/r.db" "SELECT count(*) FROM \"$t\"")
  [ "$a" = "$b" ] || { echo "FAIL: $t restored $b rows, ledger has $a" >&2; exit 1; }
done

if [ -s "$CHECK/bad" ] || [ -n "$wrong" ]; then      # save what can be saved, but never as a good backup
  mv "$ARCH.part" "$OUT/INCOMPLETE-$(basename "$ARCH")"; mv "$DUMP.part" "$OUT/INCOMPLETE-$(basename "$DUMP")"
  [ ! -s "$CHECK/bad" ] || echo "FAIL: damaged or missing policy file: $(head -3 "$CHECK/bad"). Get the file back from" \
       "an earlier backup" >&2
  echo "What there is was saved as $OUT/INCOMPLETE-*; this does not count as a backup" >&2
  exit 1
fi
mv "$ARCH.part" "$ARCH"; mv "$DUMP.part" "$DUMP"
(cd "$OUT" && shasum -a 256 "$(basename "$ARCH")" "$(basename "$DUMP")" ${MINE:+"$(basename "$MINE")"} > "SHA256SUMS-$DAY")
said=ok; [ -z "$DEST" ] || said="saved here"            # the last line is "ok" only if all is well
echo "$said: $got policy files, $(echo "$tables" | wc -w | tr -d ' ') tables -> $OUT (SHA256SUMS-$DAY)"

# 4. Off-machine copy, verified at the destination.
if [ -n "$DEST" ]; then
  if [ "$drive" != ok ] || ! copy_off "$ARCH" "$DUMP" "$OUT/SHA256SUMS-$DAY"; then
    echo "FAIL: there is no whole copy on the drive" >&2; exit 1
  fi
  device() { df -P "$1" | awk 'NR==2{print $1}'; }
  whole() {      # the disk itself: another partition of it dies with it
    info="$(diskutil info "$1" 2>/dev/null || true)"
    echo "$info" | awk -F': *' '/APFS Physical Store/{print $2; f=1} END{exit !f}' | sed 's/s[0-9]*$//' ||
      echo "$info" | awk -F': *' '/Part of Whole/{print $2}'
  }
  dev="$(device "$DEST")"; own="$(device "$DATA")"
  if [ "$dev" = "$own" ] || { [ -n "$(whole "$own")" ] && [ "$(whole "$dev")" = "$(whole "$own")" ]; } ||
     { command -v hdiutil >/dev/null && hdiutil info | grep -q "^$dev[[:space:]]"; }; then
    echo "ok: copied and verified at $D, but this is the SAME DISK (or a disk image on it): it does not count as off-machine"
  else
    echo "$DAY $D" >> "$OUT/off-machine.txt"      # read by \`glasshouse doctor\`
    echo "ok: copied and verified at $D"
  fi
fi
