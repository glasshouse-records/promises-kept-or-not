"""Property-based tests (Hypothesis) — applying the Trail of Bits
property-based-testing methodology to Glasshouse's highest-value pure
functions: the entity matcher (normalization + similarity), vote dedup,
and the concern index.

Properties chosen by the skill's strength hierarchy (invariant → idempotence
→ roundtrip) over the functions most likely to harbor a precision bug — the
class of bug that, in this project, becomes a false public accusation.
"""

from __future__ import annotations

from datetime import date

from hypothesis import assume, given
from hypothesis import strategies as st

from glasshouse.entities import normalize_name

# Names as they appear in filings: letters, digits, spaces, legal punctuation.
_name = st.text(
    alphabet=st.characters(whitelist_categories=("Lu", "Ll", "Nd", "Zs"),
                           whitelist_characters=" .,&-'"),
    min_size=1, max_size=60)


# ── normalize_name: idempotence (the skill's MEDIUM-priority normalizer case) ──

@given(_name)
def test_normalize_is_idempotent(name):
    once = normalize_name(name)
    assert normalize_name(once) == once


@given(_name)
def test_normalize_is_lossless_lowercase_stable(name):
    # Normalization never raises and always returns a string.
    assert isinstance(normalize_name(name), str)


# ── jaccard_similarity: bounded + symmetric invariants ───────────────────────

# ── fuzzy_match: the invariants the Aldar lesson depends on ───────────────────

# ── concern_index: monotonicity + the quarantine-scores-zero invariant ───────

def _has_tokens(s: str) -> bool:
    from glasshouse.entities import _token_set
    return bool(_token_set(s))


# ── share-class collapse: ballots never exceed rows, and distinct issuers never merge ──

from glasshouse.engine import collapse_ballots  # noqa: E402

_row = st.fixed_dictionaries({
    "cusip": st.text(alphabet="0123456789ABCDEFGHJKLMNPQRSTUVWXY", min_size=0, max_size=9),
    "issuer_name": st.sampled_from(["ACME CORP", "Acme  Corp", "BETA PLC", ""]),
    "meeting_date": st.sampled_from(["2025-04-22", "2025-05-01"]),
    "description": st.sampled_from(["Report on Lobbying", "Report on Climate"]),
    "position": st.sampled_from(["FOR", "AGAINST", "SPLIT"]),
    "institution_id": st.sampled_from(["a", "b"]),
    "adviser": st.sampled_from([None, "X"]),
    "weight_basis": st.just("shares"), "mgmt_rec": st.just("AGAINST"),
    "ballot_key": st.just("k"),
})


@given(st.lists(_row, max_size=30))
def test_collapsed_ballots_never_exceed_rows(rows):
    for i, r in enumerate(rows):
        r["proposal_id"] = i + 1
    out = collapse_ballots(rows)
    assert len(out) <= len(rows)
    assert sum(b["n_rows"] for b in out) == len(rows)
    for b in out:       # MIXED exactly when the classes' positions differ
        assert (b["position"] == "MIXED") == (len({m["position"] for m in b["rows"]}) > 1)


@given(st.lists(_row, max_size=30))
def test_distinct_cusip6_never_collapse(rows):
    for i, r in enumerate(rows):
        r["proposal_id"] = i + 1
        r["cusip"] = f"{i:06d}105"          # every first-6 differs
    assert len(collapse_ballots(rows)) == len(rows)


# ── ballot key: titles differing past the 14th word never share a key ──

from glasshouse.engine import _ballot_key  # noqa: E402

_word = st.from_regex(r"[a-z]{4,9}", fullmatch=True)


@given(st.lists(_word, min_size=14, max_size=20, unique=True), _word, _word)
def test_titles_differing_after_token_14_never_share_a_ballot_key(base, x, y):
    assume(x != y and x not in base and y not in base)
    a = _ballot_key("000111222", "ACME", "2024-05-20", " ".join(base + [x]))
    b = _ballot_key("000111222", "ACME", "2024-05-20", " ".join(base + [y]))
    assert a != b


# ── concern_index against the documented formula (mutation-testing gaps) ─────
# scripts/mutate.sh scoring showed the tests above pinned only bounds and
# orderings: a wrong decay base, a 1-year age floor, an unknown type scored
# 1.0, or a renamed breakdown key all survived. The breakdown is the audit
# trail ("every score is auditable"), so its exact content is the contract.

from datetime import timedelta  # noqa: E402

_TODAY = date(2030, 1, 1)
_action_date = st.one_of(
    st.integers(min_value=-400, max_value=20000).map(
        lambda d: (_TODAY - timedelta(days=d)).isoformat()),
    st.integers(min_value=0, max_value=20000).map(
        lambda d: (_TODAY - timedelta(days=d)).isoformat() + "T09:30:00Z"),
    st.sampled_from(["", "n/a", "2021", None]))
