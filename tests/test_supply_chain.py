"""Supply-chain invariants for CI and the build.

These guard against the quiet regressions that make a public project easy to
compromise: a workflow step pinned to a mutable tag (a hijacked tag can inject
code), or CI installing whatever versions PyPI serves today (non-reproducible,
and a malicious new release of any transitive dependency would run unchecked).
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORKFLOWS = sorted((ROOT / ".github" / "workflows").glob("*.yml"))
LOCK = ROOT / "requirements" / "ci.txt"

USES = re.compile(r"^\s*-?\s*uses:\s*(\S+)", re.MULTILINE)
SHA_PIN = re.compile(r"^[\w.-]+/[\w./-]+@[0-9a-f]{40}$")


def test_workflows_exist():
    assert WORKFLOWS, "no workflow files found"


def test_every_action_is_pinned_to_a_full_commit_sha():
    unpinned = []
    for wf in WORKFLOWS:
        for ref in USES.findall(wf.read_text()):
            if ref.startswith("./"):  # local actions are versioned with the repo
                continue
            if not SHA_PIN.match(ref):
                unpinned.append(f"{wf.name}: {ref}")
    assert not unpinned, "actions must be pinned to a 40-char commit SHA:\n" + "\n".join(unpinned)


def test_lockfile_exists_and_every_requirement_is_hashed():
    assert LOCK.exists(), "requirements/ci.txt missing — run scripts/lock.sh"
    text = LOCK.read_text()
    # A requirement starts at column 0 with a project name and a == pin.
    reqs = re.findall(r"^([A-Za-z0-9][A-Za-z0-9._-]*==\S+)", text, re.MULTILINE)
    assert reqs, "lockfile has no pinned requirements"
    blocks = re.split(r"^(?=[A-Za-z0-9][A-Za-z0-9._-]*==)", text, flags=re.MULTILINE)
    unhashed = [b.splitlines()[0] for b in blocks if "==" in b.splitlines()[0] and "--hash=sha256:" not in b]
    assert not unhashed, "unhashed lock entries:\n" + "\n".join(unhashed)


def test_ci_installs_from_the_hashed_lock_and_checks_consistency():
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text()
    assert "--require-hashes -r requirements/ci.txt" in ci
    assert "pip install --no-deps --no-build-isolation -e ." in ci, "build backend must come from the hashed lock, not an unverified download"
    assert "pip check" in ci, "pip check catches drift between the lock and pyproject floors"


def test_ci_audits_its_own_workflows_with_zizmor():
    """zizmor catches workflow-level attacks the pin test cannot: template
    injection from PR titles/branch names, dangerous triggers, credential
    persistence. It must block CI, not just advise."""
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text()
    assert "zizmor --offline .github/workflows" in ci
    assert re.search(r"^zizmor==", LOCK.read_text(), re.MULTILINE), "zizmor must come from the hashed lock"
