#!/bin/sh
# .venv-release: exactly the packages of requirements/ci.txt. The text extractors decide what the
# policy archive says, so a release is built with these and no others. Needs the network once.
set -eu
cd "$(dirname "$0")/.."
PY=${RELEASE_PYTHON:-python3.12}
command -v "$PY" >/dev/null || { echo "$PY is missing: install Python 3.12, or name it in RELEASE_PYTHON"; exit 1; }
if [ ! -x .venv-release/bin/glasshouse ] || ! cmp -s requirements/ci.txt .venv-release/lock.txt; then
  rm -rf .venv-release
  "$PY" -m venv .venv-release
  .venv-release/bin/pip install --quiet --require-hashes -r requirements/ci.txt
  .venv-release/bin/pip install --quiet --no-deps --no-build-isolation -e .
  cp requirements/ci.txt .venv-release/lock.txt
fi
.venv-release/bin/python -c "
from glasshouse.release import unlocked_packages
wrong = unlocked_packages()
raise SystemExit('not the locked versions: ' + '; '.join(wrong[:5]) if wrong else 0)"
