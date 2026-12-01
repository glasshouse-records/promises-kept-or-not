"""sentences(): a long chunk is split, never dropped (ROADMAP 6(p))."""
from __future__ import annotations

from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from glasshouse.engine import _TRANS, _WS, sentences

COL = Path(__file__).resolve().parents[1] / ("data/commitments/columbia/"
      "corporate-governance-guidelines__2026-11-18__9c631a76.pdf")


def _flat(text: str) -> str:
    return _WS.sub(" ", text.translate(_TRANS)).strip()


def test_backspace_is_a_full_stop():
    text = ("The board reviews the policy every year\x08 Directors must disclose conflicts "
            "of interest promptly\x08 Votes are cast in the interest of clients\x08")
    out = sentences(text)
    assert len(out) == 3
    assert out[0].endswith("every year.")


def test_long_run_on_chunk_is_split_not_dropped():
    words = [f"word{i}" for i in range(600)]          # ~4,000 chars, no full stop
    out = sentences(" ".join(words))
    assert out and all(len(s) <= 900 for s in out)
    assert {w for s in out for w in s.split()} >= set(words)


def test_bullets_split_before_whitespace_cut():
    item = "Directors shall act independently of management " * 6
    text = " • ".join([item.strip()] * 5)
    out = sentences(text)
    assert all(len(s) <= 900 for s in out) and len(out) >= 2
    assert out[1].startswith("•")


def test_overlap_keeps_a_200_char_quote_whole():
    words = [f"w{i:04d}" for i in range(700)]
    flat = " ".join(words)
    out = sentences(flat)
    for start in range(0, len(flat) - 200, 37):
        quote = flat[start:start + 200]
        assert any(quote in s for s in out), start


@settings(max_examples=200, deadline=None)
@given(st.text(alphabet=st.characters(blacklist_categories=("Cs",)), max_size=3000))
def test_no_word_lost_and_none_too_long(text):
    out = sentences(text)
    assert all(len(s) <= 900 for s in out)
    got = {w for s in out for w in s.split()}
    flat = _flat(text)
    # chunks as the splitter sees them: a word in a >=30-char chunk must survive
    from glasshouse.engine import _SPLIT
    for chunk in _SPLIT.split(flat.replace("\x08", ".")):
        chunk = chunk.strip()
        if len(chunk) >= 30:
            for w in chunk.split():
                assert w in got or any(w in g for g in got), w


@pytest.mark.skipif(not COL.is_file(), reason="commitment 132 file absent")
def test_commitment_132_columbia_keeps_its_text():
    from glasshouse.contradictions import extract_text
    out = sentences(extract_text(COL))
    assert len(out) >= 300
    assert all(len(s) <= 900 for s in out)


@pytest.mark.skipif(not COL.is_file(), reason="commitment 132 file absent")
def test_commitment_132_old_sentences_still_present():
    from glasshouse.contradictions import extract_text
    from glasshouse.engine import _SPLIT
    text = extract_text(COL)
    old = [s.strip() for s in _SPLIT.split(_WS.sub(" ", text.translate({k: v for k, v in _TRANS.items() if k != 8})).strip()) if 30 <= len(s.strip()) <= 900]
    assert len(old) == 23
    new = sentences(text)
    # an old sentence may now be cut at a \x08 full stop or in a long piece, never lost
    parts = [q.strip() for s in old for q in _SPLIT.split(s.replace("\x08", "."))
             if len(q.strip()) >= 30]
    assert parts and all(any(q in n for n in new) for q in parts)
