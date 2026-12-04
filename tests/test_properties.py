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

from glasshouse.entities import _CUSIP_RE, fuzzy_match, jaccard_similarity, normalize_name
from glasshouse.scoring import SEVERITY, concern_index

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

@given(_name, _name)
def test_jaccard_bounded_and_symmetric(a, b):
    s = jaccard_similarity(a, b)
    assert 0.0 <= s <= 1.0
    assert jaccard_similarity(a, b) == jaccard_similarity(b, a)


@given(_name)
def test_jaccard_self_is_one_when_tokens_exist(a):
    assume(_has_tokens(a))
    assert jaccard_similarity(a, a) == 1.0


# ── fuzzy_match: the invariants the Aldar lesson depends on ───────────────────

@given(_name, _name)
def test_fuzzy_score_bounded_and_symmetric(a, b):
    m1, s1 = fuzzy_match(a, b)
    m2, s2 = fuzzy_match(b, a)
    assert 0.0 <= s1 <= 1.0
    assert s1 == s2 and m1 == m2  # match is symmetric — direction must not matter


@given(_name)
def test_fuzzy_self_match(a):
    assume(_has_tokens(a) and not _CUSIP_RE.match(a.strip().upper()))
    matched, score = fuzzy_match(a, a)
    assert matched and score == 1.0


@given(st.from_regex(r"[0-9A-Z]{9}", fullmatch=True), _name)
def test_cusip_never_fuzzy_matches_a_name(cusip, name):
    # A CUSIP-shaped string must never fuzzy-match a company name — the guard
    # that keeps bare identifiers from colliding with text.
    assume(_CUSIP_RE.match(cusip))
    assume(not _CUSIP_RE.match(name.strip().upper()))
    matched, _ = fuzzy_match(cusip, name)
    assert matched is False


# ── concern_index: monotonicity + the quarantine-scores-zero invariant ───────

_scored_types = sorted(k for k, v in SEVERITY.items() if v > 0)


@given(st.lists(st.sampled_from(sorted(SEVERITY)), min_size=0, max_size=12))
def test_concern_score_bounded_and_quarantine_is_zero(types):
    actions = [{"resolution_type": t, "action_date": "2024-01-01"} for t in types]
    s = concern_index(actions, today=date(2026, 1, 1))
    assert 0.0 <= s["score"] <= 100.0
    # Only severity>0 types are scored; allegation/unverified contribute nothing.
    assert s["n_scored_actions"] == sum(1 for t in types if SEVERITY[t] > 0)


@given(st.sampled_from(_scored_types), st.sampled_from(_scored_types))
def test_concern_monotonic_in_severity(t_low, t_high):
    assume(SEVERITY[t_low] <= SEVERITY[t_high])
    today = date(2026, 1, 1)
    lo = concern_index([{"resolution_type": t_low, "action_date": "2024-01-01"}], today=today)
    hi = concern_index([{"resolution_type": t_high, "action_date": "2024-01-01"}], today=today)
    assert hi["raw"] >= lo["raw"]


@given(st.integers(min_value=0, max_value=40))
def test_concern_recency_decays(years_ago):
    today = date(2026, 1, 1)
    recent = concern_index([{"resolution_type": "guilty_plea", "action_date": "2025-01-01"}],
                           today=today)
    old = concern_index([{"resolution_type": "guilty_plea",
                          "action_date": f"{2025 - years_ago}-01-01"}], today=today)
    # Older same-severity action never scores higher than a recent one.
    assert old["raw"] <= recent["raw"] + 1e-9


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

import math  # noqa: E402
from datetime import timedelta  # noqa: E402

_TODAY = date(2030, 1, 1)
_action_type = st.one_of(st.sampled_from(sorted(SEVERITY)),
                         st.sampled_from(["new_kind", "", "GUILTY_PLEA"]))
_action_date = st.one_of(
    st.integers(min_value=-400, max_value=20000).map(
        lambda d: (_TODAY - timedelta(days=d)).isoformat()),
    st.integers(min_value=0, max_value=20000).map(
        lambda d: (_TODAY - timedelta(days=d)).isoformat() + "T09:30:00Z"),
    st.sampled_from(["", "n/a", "2021", None]))


def _documented_concern(actions):
    """The formula exactly as METHODOLOGY.md / the scoring docstring state it."""
    parts = []
    for a in actions:
        sev = SEVERITY.get(a["resolution_type"], 0.0)  # unknown types score zero
        if not sev:
            continue
        try:
            age = max(0.0, (_TODAY - date.fromisoformat(a.get("action_date", "")[:10])).days / 365.25)
        except (TypeError, ValueError):
            age = 10.0  # undated: discounted as if ten years old
        decay = 0.5 ** (age / 5)
        parts.append({"resolution_type": a["resolution_type"],
                      "action_date": a.get("action_date", ""), "severity": sev,
                      "decay": round(decay, 3), "contribution": sev * decay})
    mult = min(2.0, 1 + 0.15 * max(0, len(parts) - 1))
    raw = mult * sum(p["contribution"] for p in parts)
    return {"raw": round(raw, 2), "score": round(100 * (1 - math.exp(-raw / 20)), 1),
            "n_scored_actions": len(parts), "recidivism_multiplier": round(mult, 2),
            "breakdown": parts}


@given(st.lists(st.tuples(_action_type, _action_date, st.booleans()), max_size=10))
def test_concern_index_matches_documented_formula(rows):
    actions = []
    for t, d, has_date in rows:
        a = {"resolution_type": t}
        if has_date:
            a["action_date"] = d
        actions.append(a)
    got = concern_index(actions, today=_TODAY)
    want = _documented_concern(actions)
    assert got["breakdown"] == want["breakdown"]
    assert got == want


def test_concern_index_anchor_values():
    """Hand-computed anchors, independent of any re-implementation."""
    def one(t, d):
        return concern_index([{"resolution_type": t, "action_date": d}], today=_TODAY)
    assert one("guilty_plea", "2030-01-01")["breakdown"][0]["decay"] == 1.0   # no age floor
    assert one("guilty_plea", "2030-06-01")["breakdown"][0]["decay"] == 1.0   # future: age 0
    assert one("guilty_plea", "2020-01-01")["breakdown"][0]["decay"] == 0.25  # 10y = 2 half-lives
    assert one("guilty_plea", "undated")["breakdown"][0]["decay"] == 0.25     # undated = 10y
    assert one("guilty_plea", "2020-01-01T12:00:00Z")["raw"] == 2.5          # timestamps parse
    assert one("some_new_type", "2030-01-01")["n_scored_actions"] == 0       # unknown: zero
    s = one("dpa", "2030-01-01")
    assert (s["raw"], s["score"], s["recidivism_multiplier"]) == (7.0, 29.5, 1.0)
