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
# Read-only on the ledger. Never deletes anything.
set -euo pipefail

DATA="${GLASSHOUSE_DATA:-$(cd "$(dirname "$0")/.." && pwd)/data}"
DEST="${1:-}"
DAY="$(date -u +%Y-%m-%d)"
OUT="$DATA/backups"
mkdir -p "$OUT"

ARCH="$OUT/commitments-$DAY.tgz"
DUMP="$OUT/ledger-irreplaceable-$DAY.sql.gz"
BIG="'votes','holdings','fund_series','filings','enforcement_actions'"

# 1. Policy archive.
tar -czf "$ARCH" -C "$DATA" commitments
want=$(find "$DATA/commitments" -type f | wc -l | tr -d ' ')
got=$(tar -tzf "$ARCH" | grep -vc '/$' || true)
[ "$want" = "$got" ] || { echo "FAIL: archive has $got files, expected $want" >&2; exit 1; }

# 2. Irreplaceable ledger tables, verified by restoring into a scratch db.
tables=$(sqlite3 -readonly "$DATA/glasshouse.db" \
  "SELECT name FROM sqlite_master WHERE type='table' AND name NOT IN ($BIG) AND name NOT LIKE 'sqlite_%'")
# shellcheck disable=SC2086
sqlite3 -readonly "$DATA/glasshouse.db" ".dump $(echo $tables)" | gzip -9 > "$DUMP"
CHECK="$(mktemp -d)"; trap 'rm -rf "$CHECK"' EXIT
gunzip -c "$DUMP" | sqlite3 "$CHECK/r.db"
for t in $tables; do
  a=$(sqlite3 -readonly "$DATA/glasshouse.db" "SELECT count(*) FROM \"$t\"")
  b=$(sqlite3 "$CHECK/r.db" "SELECT count(*) FROM \"$t\"")
  [ "$a" = "$b" ] || { echo "FAIL: $t restored $b rows, ledger has $a" >&2; exit 1; }
done

(cd "$OUT" && shasum -a 256 "$(basename "$ARCH")" "$(basename "$DUMP")" > "SHA256SUMS-$DAY")
echo "ok: $got policy files, $(echo "$tables" | wc -w | tr -d ' ') tables -> $OUT (SHA256SUMS-$DAY)"

# 3. Off-machine copy, verified at the destination.
if [ -n "$DEST" ]; then
  [ -d "$DEST" ] || { echo "FAIL: $DEST is not a directory (drive not mounted?)" >&2; exit 1; }
  D="$DEST/glasshouse-backup"; mkdir -p "$D"
  cp "$ARCH" "$DUMP" "$OUT/SHA256SUMS-$DAY" "$D/"
  (cd "$D" && shasum -a 256 -c "SHA256SUMS-$DAY" >/dev/null) \
    || { echo "FAIL: copy at $D does not match its checksums" >&2; exit 1; }
  echo "ok: copied and verified at $D"
fi
