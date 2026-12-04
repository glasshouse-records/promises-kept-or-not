#!/bin/sh
# Mutation testing for one module: do the tests notice when the code is wrong?
#
#   scripts/mutate.sh <module> [mutant-glob ...]     e.g. scoring, ingest/npx
#   scripts/mutate.sh <preset>                       dedupe | engine-rates
#   scripts/mutate.sh <module|preset> --show <name>  one mutant's diff
#   MUTATE_TESTS="tests/a.py tests/b.py" scripts/mutate.sh ...   pick the tests
#
# <module> is a path under src/glasshouse without .py. Globs narrow the run to
# some functions (mutant names look like glasshouse.ledger.x_dedupe_votes__mutmut_7).
# Prints a summary and the surviving mutants. Local only, never in CI: the
# targets are the code that decides what a vote/holding is and whether it is
# counted once (docs/WORKFLOW.md lists them and the triage of the last run).
#
# Why a runner: mutmut 3 copies src/ into mutants/ and must import that
# mutated copy. This runs it from a dedicated venv (.venv-mutate) holding the
# dependencies but NOT glasshouse, so nothing can import the unmutated
# package, and with pytest<9 (mutmut 3.6 reads a pytest-private attribute
# that pytest 9 removed). It works in a scratch copy of the working tree
# with a [tool.mutmut] section written for the one target; the repo itself
# is never touched, and data/ (gitignored) is never copied.
set -eu
cd "$(dirname "$0")/.."
REPO=$(pwd)
[ $# -ge 1 ] || { sed -n '2,13p' "$0"; exit 2; }
MOD=${1%.py}; shift
# Presets: the high-stakes slices of large modules, with the tests that own them.
case "$MOD" in
  dedupe)
    MOD=ledger
    [ "${1:-}" = "--show" ] || set -- 'glasshouse.ledger.x_dedupe_votes*' \
      'glasshouse.ledger.x__supersede_amended*' 'glasshouse.ledger.x_duplicate_flags_stale*' \
      'glasshouse.ledger.x_dedupe_enforcement*' "$@"
    : "${MUTATE_TESTS:=$(grep -lE 'dedupe_votes|_supersede_amended|duplicate_flags_stale|dedupe_enforcement' tests/test_*.py | tr '\n' ' ')}"
    : "${MUTATE_DIR:=${TMPDIR:-/tmp}/glasshouse-mutate/dedupe}" ;;
  engine-rates)
    MOD=engine
    [ "${1:-}" = "--show" ] || set -- 'glasshouse.engine.x_position_from_shares*' \
      'glasshouse.engine.x__ballot_key*' 'glasshouse.engine.x__ballot_tokens*' \
      'glasshouse.engine.x__days_apart*' 'glasshouse.engine.x__merge_ballot_keys*' \
      'glasshouse.engine.x_proposal_key*' 'glasshouse.engine.x_share_class_key*' \
      'glasshouse.engine.x_collapse_ballots*' 'glasshouse.engine.x__series_position*' \
      'glasshouse.engine.*_tally*' 'glasshouse.engine.*_peer_median*' "$@"
    : "${MUTATE_TESTS:=$(grep -lE 'position_from_shares|collapse_ballots|_merge_ballot_keys|_ballot_key|proposal_key|share_class_key|_series_position|_tally|_peer_median|Engine\(|engine\.call' tests/test_*.py | tr '\n' ' ')}"
    : "${MUTATE_DIR:=${TMPDIR:-/tmp}/glasshouse-mutate/engine-rates}" ;;
esac
SRCFILE="src/glasshouse/$MOD.py"
[ -f "$SRCFILE" ] || { echo "no such module: $SRCFILE" >&2; exit 2; }
DOTTED="glasshouse.$(echo "$MOD" | tr / .)"

VENV=${MUTATE_VENV:-$REPO/.venv-mutate}
PY=${MUTATE_PYTHON:-python3.12}
if [ ! -x "$VENV/bin/mutmut" ]; then
  echo "creating $VENV (dependencies only, glasshouse deliberately NOT installed)"
  "$PY" -m venv "$VENV"
  deps=$("$VENV/bin/python" -c 'import tomllib;print(" ".join(tomllib.load(open("pyproject.toml","rb"))["project"]["dependencies"]+[d for x in ("release","mcp") for d in tomllib.load(open("pyproject.toml","rb"))["project"]["optional-dependencies"][x]]))')
  # shellcheck disable=SC2086
  "$VENV/bin/pip" install -q $deps "pytest<9" hypothesis "mutmut==3.6.0"
fi
if "$VENV/bin/python" -c 'import glasshouse' 2>/dev/null; then
  echo "refusing: glasshouse is importable in $VENV; mutants would be bypassed" >&2; exit 2
fi

# Tests: MUTATE_TESTS, else every test file that names the module.
base=$(basename "$MOD")
TESTS=${MUTATE_TESTS:-$(grep -lE "(from glasshouse[a-z_.]* import .*\b$base\b|$DOTTED\b)" tests/test_*.py | tr '\n' ' ')}
[ -n "$TESTS" ] || { echo "no tests found for $MOD; set MUTATE_TESTS" >&2; exit 2; }

WORK=${MUTATE_DIR:-${TMPDIR:-/tmp}/glasshouse-mutate/$(echo "$MOD" | tr / _)}
mkdir -p "$WORK"
cd "$WORK"
if [ "${1:-}" = "--show" ]; then exec "$VENV/bin/mutmut" show "$2"; fi

# Fresh copy of the working tree (tracked + untracked, minus ignored), so
# tests written since the last commit count too. Mutants are regenerated.
rm -rf mutants
(cd "$REPO" && git ls-files -z --cached --others --exclude-standard \
  | tar --null -T - -cf -) | tar xf -
python3 - "$SRCFILE" "$TESTS" >>pyproject.toml <<'EOF'
import os, sys
src, tests = sys.argv[1], sys.argv[2].split()
# Tests read config/, docs/ etc. relative to the package; mutmut's sandbox
# only copies src/ and tests/ unless told otherwise.
top = sorted(set(os.listdir(".")) - {"src", "tests", "pyproject.toml", "mutants",
                                   "run.log", "results.txt"})
q = lambda xs: "[" + ", ".join(f'"{x}"' for x in xs) + "]"
print("\n[tool.mutmut]")
print(f'only_mutate = ["{src}"]')
print("also_copy = " + q(top))
print("pytest_add_cli_args_test_selection = " + q(tests))
print('pytest_add_cli_args = ["-p", "no:cacheprovider", "-q"]')
EOF

echo "mutating $SRCFILE against: $TESTS"
"$VENV/bin/mutmut" run "$@" >run.log 2>&1 || { tail -40 run.log; exit 1; }
"$VENV/bin/mutmut" results --all true 2>/dev/null | grep -E "^ *$DOTTED" >results.txt || true
n() { grep -c "$1" results.txt || true; }
echo "$(n ': killed') killed, $(n ': survived') survived, $(n ': no tests') untested," \
     "$(n ': timeout') timeout ($(n ': not checked') outside the globs, not run)"
echo "--- surviving / untested mutants ($DOTTED) ---"
grep -E ": (survived|no tests|timeout|suspicious)" results.txt || echo "(none)"
echo "inspect one: scripts/mutate.sh $MOD --show <name>"
