#!/usr/bin/env bash
# Regenerate requirements/ci.txt: the exact, hash-locked dependency set CI installs.
#
# Why: pyproject.toml declares honest MINIMUM versions (so researchers can install
# the package alongside other tools). CI and release builds install this lock
# instead, so a build is reproducible and a tampered or hijacked release of any
# dependency fails its hash check rather than running.
#
# The lock is resolved inside Linux x86-64 / Python 3.12 — the same platform CI
# uses — so it is correct for CI regardless of the machine you run this on.
# Run it after changing dependencies in pyproject.toml; CI's `pip check` fails if
# the lock and pyproject.toml disagree.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
OUT="$(mktemp -d)"
trap 'rm -rf "$OUT"' EXIT

docker run --rm --platform linux/amd64 \
  -v "$ROOT":/src:ro -v "$OUT":/out \
  python:3.12-slim sh -euc '
    pip install --quiet --disable-pip-version-check "pip-tools==7.7.0"
    mkdir -p /tmp/w && cd /src && tar --exclude=./data --exclude=./.venv --exclude=./.git -cf - . | tar -xf - -C /tmp/w
    cd /tmp/w && mkdir -p requirements
    pip-compile --quiet --allow-unsafe --all-build-deps --extra=dev --extra=release \
      --generate-hashes --strip-extras --output-file=requirements/ci.txt pyproject.toml
    cp requirements/ci.txt /out/ci.txt
  '

mkdir -p "$ROOT/requirements"
cp "$OUT/ci.txt" "$ROOT/requirements/ci.txt"
echo "wrote requirements/ci.txt ($(grep -c '==' "$ROOT/requirements/ci.txt") pinned packages)"
