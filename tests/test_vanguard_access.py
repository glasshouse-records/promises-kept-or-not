"""Vanguard's site has refused the program (403) since 2026-12-21: documented, not evaded."""

from pathlib import Path

import pytest

from glasshouse import registry
from glasshouse.doctor import apply_access

LABELS = ("us-proxy-voting-policy", "us-proxy-voting-policy-vcm")
ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("label", LABELS)
def test_vanguard_refusal_is_documented_as_blocked_not_gone(label):
    doc = {d["label"]: d for d in registry.load()["vanguard"]["commitments"]}[label]
    # The official address stays configured, so the capture resumes by itself when the site answers.
    assert doc["url"].startswith("https://corporate.vanguard.com/content/dam/corp/about-our-funds/pdf/")
    ok, detail = apply_access(doc, False, "fetch failed: 403 Client Error: Forbidden", "error")
    assert ok and "blocked, documented" in detail


def test_vanguard_block_is_in_the_source_access_notes():
    notes = (ROOT / "METHODOLOGY.md").read_text()
    assert "corporate.vanguard.com" in notes
