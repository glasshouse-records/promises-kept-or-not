#!/usr/bin/env bash
# Back up what cannot be re-downloaded, verify it, and optionally copy it off
# this computer.
#
#   scripts/backup.sh                 # make + verify backups in data/backups/
#   scripts/backup.sh /Volumes/USB    # ...and copy them to a drive or synced folder
#
# What counts as irreplaceable:
#   - data/commitments/  the captured policy documents. A policy page that has
#                        since changed or disappeared cannot be fetched again,
#                        and releases publish only their hashes.
#   - the ledger's small tables: human review decisions and notes (findings,
#     triage), capture records, curated entities. Dumped as SQL.
# The big tables (votes, holdings, fund_series, filings, enforcement_actions)
# are re-downloadable from public sources and are left out on purpose: they are
# ~17 GB and a backup nobody can afford to copy is a backup that doesn't happen.
#
# Read-only on the ledger. Everything is written under a .part name, checked, and only then
# takes the place of an earlier backup of the same day: a failed run harms no good copy.
set -euo pipefail

DATA="${GLASSHOUSE_DATA:-$(cd "$(dirname "$0")/.." && pwd)/data}"
DEST="${1:-}"
DAY="$(date -u +%Y-%m-%d)"
OUT="$DATA/backups"
mkdir -p "$OUT"

ARCH="$OUT/commitments-$DAY.tgz"
DUMP="$OUT/ledger-irreplaceable-$DAY.sql.gz"
# A cleanly closed ledger has no -wal file, and sqlite3 -readonly cannot open it then.
DB="file:$DATA/glasshouse.db?mode=ro"
[ -s "$DATA/glasshouse.db-wal" ] || DB="$DB&immutable=1"
BIG="'votes','holdings','fund_series','filings','enforcement_actions'"

CHECK="$(mktemp -d)"; trap 'rm -rf "$CHECK" "$ARCH.part" "$DUMP.part"' EXIT

# 1. Policy archive.
tar -czf "$ARCH.part" -C "$DATA" commitments
want=$(find "$DATA/commitments" -type f | wc -l | tr -d ' ')
got=$(tar -tzf "$ARCH.part" | grep -vc '/$' || true)
[ "$want" = "$got" ] || { echo "FAIL: archive has $got files, expected $want" >&2; exit 1; }

# Every file the ledger names must be in the archive and say what the ledger says it said:
# unpacked again and compared by content. A count alone sees neither a lost nor a cut file.
tar -xzf "$ARCH.part" -C "$CHECK"
sqlite3 -separator '|' "$DB" "SELECT sha256, content_path FROM commitments WHERE content_path != ''" |
while IFS='|' read -r sha f; do
  [ -f "$CHECK/commitments/${f#*commitments/}" ] || { echo "FAIL: missing policy file $f" >&2; exit 1; }
  echo "$sha  commitments/${f#*commitments/}"
done > "$CHECK/sums"
(cd "$CHECK" && shasum -a 256 -c sums 2>/dev/null | grep -v ': OK$' > bad) || true
[ ! -s "$CHECK/bad" ] || { echo "FAIL: damaged policy file: $(head -3 "$CHECK/bad")" >&2; exit 1; }
rm -rf "$CHECK/commitments"

# 2. Irreplaceable ledger tables, verified by restoring into a scratch db.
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

mv "$ARCH.part" "$ARCH"; mv "$DUMP.part" "$DUMP"
(cd "$OUT" && shasum -a 256 "$(basename "$ARCH")" "$(basename "$DUMP")" > "SHA256SUMS-$DAY")
echo "ok: $got policy files, $(echo "$tables" | wc -w | tr -d ' ') tables -> $OUT (SHA256SUMS-$DAY)"

# 3. Off-machine copy, verified at the destination.
if [ -n "$DEST" ]; then
  [ -d "$DEST" ] || { echo "FAIL: $DEST is not a directory (drive not mounted?)" >&2; exit 1; }
  D="$DEST/glasshouse-backup"; mkdir -p "$D"
  for f in "$ARCH" "$DUMP" "$OUT/SHA256SUMS-$DAY"; do
    n="$(basename "$f")"
    if ! cp "$f" "$D/$n.part" || ! cmp -s "$f" "$D/$n.part"; then
      rm -f "$D/$n.part"
      echo "FAIL: copy at $D is not whole (drive full?); earlier backups there are untouched" >&2; exit 1
    fi
  done
  for f in "$ARCH" "$DUMP" "$OUT/SHA256SUMS-$DAY"; do mv "$D/$(basename "$f").part" "$D/$(basename "$f")"; done
  dev="$(df -P "$DEST" | awk 'NR==2{print $1}')"
  if [ "$dev" = "$(df -P "$DATA" | awk 'NR==2{print $1}')" ] ||
     { command -v hdiutil >/dev/null && hdiutil info | grep -q "^$dev[[:space:]]"; }; then
    echo "ok: copied and verified at $D, but this is the SAME DISK (or a disk image on it): it does not count as off-machine"
  else
    echo "$DAY $D" >> "$OUT/off-machine.txt"      # read by \`glasshouse doctor\`
    echo "ok: copied and verified at $D"
  fi
fi
