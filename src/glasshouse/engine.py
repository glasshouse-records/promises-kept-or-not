"""The evidence engine — the query surface an investigator works through.

Everything else in this package was built around one pre-chosen pattern
(say-vs-do, by theme). An investigator does not know the pattern in advance:
they ask a question, look at what comes back, and ask the next one. This module
is the set of questions the record can answer, each returned with the citation
needed to check it by hand.

Three design decisions, each fixing something the earlier analysis got wrong:

  1. THE UNIT IS THE PROPOSAL, NOT THE BALLOT LINE. An N-PX filing reports one
     line per fund per ballot item, so a manager with 60 index funds holding
     Exxon casts "60 votes" on one proposal. The ledger holds 105,795
     shareholder-proposal lines that are only ~19,700 distinct proposals.
     Rates computed over lines weight a proposal by how many funds hold the
     stock. Here each (manager, company, meeting, proposal) counts once, with
     the line split kept so a manager voting both ways is visible as SPLIT.

  2. SAY IS TIME-ALIGNED TO DO. A vote is only ever set against the policy
     version that was public on the day of the meeting.

  3. IT IS A DERIVED INDEX, NOT THE LEDGER. `data/engine.db` is rebuilt from the
     ledger by `build()` and can be deleted at any time. It never holds a fact
     that is not recomputable, and nothing here writes to the ledger.

Every tool returns the same envelope: {tool, args, result, caveats}. Records
inside `result` carry the ids (`proposal_id`, `commitment_id`, accession,
source_url) that `verify.py` resolves when it checks a draft.
"""

from __future__ import annotations

import hashlib
import inspect
import json
import logging
import re
import sqlite3
import statistics
import time
import unicodedata
from collections import Counter, defaultdict
from datetime import UTC, date, datetime
from pathlib import Path

from .contradictions import (
    THEMES,
    bound_body,
    extract_text,
    identity_hash,
    proposal_is_oppositional,
)
from .http import DATA_DIR
from .ledger import (
    DB_PATH,
    NON_LEGACY_VOTE_SQL,
    _thousands_filings,
    iso_meeting_date,
    proposer_sql,
    vote_code,
)

logger = logging.getLogger(__name__)

ENGINE_PATH = DATA_DIR / "engine.db"


class EngineBuildError(RuntimeError):
    """The build refused to run: its output would be wrong."""

SCHEMA = """
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE proposals (
    proposal_id    INTEGER PRIMARY KEY,
    institution_id TEXT NOT NULL,
    issuer_name    TEXT,
    cusip          TEXT,
    meeting_date   TEXT,            -- ISO
    year           INTEGER,
    description    TEXT,
    category       TEXT,
    mgmt_rec       TEXT,            -- vote vs management: WITH | AGAINST | MIXED | ''
    position       TEXT NOT NULL,   -- FOR | AGAINST | ABSTAIN | SPLIT | NONE
    n_lines        INTEGER, n_for INTEGER, n_against INTEGER, n_other INTEGER,
    themes         TEXT NOT NULL DEFAULT '',   -- ',climate,nature,' form
    oppositional   INTEGER NOT NULL DEFAULT 0, -- asks to ROLL BACK the theme, or its direction is unclear
    ballot_key     TEXT,            -- same proposal across managers
    accession      TEXT, source_url TEXT, vote_id INTEGER,
    adviser        TEXT,            -- voting adviser key; NULL unless the institution has
                                    -- 2+ known advisers (then 'unlabelled' = no adviser on record)
    weight_basis   TEXT             -- 'lines' = 2022-23 legacy era (no share counts filed; the
                                    -- position counts lines) | 'shares' = XML, share-weighted |
                                    -- 'xml-no-shares' = XML whose lines filed no share counts
    ,isin_country  TEXT             -- as director_votes.isin_country (ISIN issuer country;
                                    -- NULL if none, malformed or lines disagree)
);
CREATE INDEX ix_p_inst ON proposals(institution_id, year);
CREATE INDEX ix_p_ballot ON proposals(ballot_key);
CREATE TABLE proposal_lines (     -- the fund lines each proposal was built from (exact
    proposal_id INTEGER NOT NULL, -- membership; lets fund_record skip a ledger scan)
    vote_series TEXT, how_voted TEXT, shares REAL
);
CREATE INDEX ix_pl_series ON proposal_lines(vote_series);
CREATE INDEX ix_pl_pid ON proposal_lines(proposal_id);
CREATE INDEX ix_p_cusip ON proposals(cusip);
CREATE VIRTUAL TABLE proposal_fts USING fts5(description, issuer_name, content='');
CREATE TABLE director_votes (
    director_id    INTEGER PRIMARY KEY,
    institution_id TEXT NOT NULL,
    issuer_name    TEXT, cusip TEXT,
    meeting_date   TEXT, year INTEGER,
    nominee_item   TEXT,            -- the ballot line as filed (names the nominee)
    position       TEXT NOT NULL,   -- FOR | AGAINST (incl. WITHHOLD) | ABSTAIN | SPLIT | NONE
    n_lines INTEGER, n_for INTEGER, n_against INTEGER, n_other INTEGER,
    meeting_key    TEXT,            -- same meeting across managers ('' if no CUSIP)
    accession      TEXT, source_url TEXT, vote_id INTEGER,
    isin_country   TEXT,            -- country that ISSUED the ISIN (not where the company
                                    -- is run); NULL if none, malformed or lines disagree
    adviser        TEXT,            -- as proposals.adviser
    weight_basis   TEXT             -- as proposals.weight_basis
);
CREATE TABLE pay_votes (          -- say-on-pay: management's SECTION 14A items
    pay_id         INTEGER PRIMARY KEY,
    institution_id TEXT NOT NULL,
    issuer_name    TEXT, cusip TEXT,
    meeting_date   TEXT, year INTEGER,
    description    TEXT,            -- the ballot line as filed
    kind           TEXT NOT NULL,   -- approval (FOR/AGAINST) | merger (payments in a takeover) | frequency (1/2/3 years: not for/against)
    position       TEXT NOT NULL,   -- as director_votes.position
    n_lines INTEGER, n_for INTEGER, n_against INTEGER, n_other INTEGER,
    meeting_key    TEXT,
    accession      TEXT, source_url TEXT, vote_id INTEGER,
    isin_country   TEXT,
    adviser        TEXT,            -- as proposals.adviser
    weight_basis   TEXT             -- as proposals.weight_basis
);
CREATE INDEX ix_pay_inst ON pay_votes(institution_id, year);
CREATE INDEX ix_pay_country ON pay_votes(isin_country);
CREATE INDEX ix_d_country ON director_votes(isin_country);
CREATE INDEX ix_d_inst ON director_votes(institution_id, year);
CREATE INDEX ix_d_meeting ON director_votes(meeting_key);
CREATE INDEX ix_d_cusip ON director_votes(cusip);
CREATE TABLE policy_versions (
    commitment_id  INTEGER PRIMARY KEY,   -- ledger commitments.id
    institution_id TEXT, doc_label TEXT, url TEXT,
    captured TEXT,                 -- ISO date the text was demonstrably public
    authored TEXT,                 -- date the manager's own software wrote
    via TEXT,                      -- wayback | live
    wayback_url TEXT, sha256 TEXT, n_sentences INTEGER,
    adviser TEXT,                  -- whose policy this is (config adviser_key/history), or NULL
    adviser_key_date TEXT,         -- the date that key was resolved on (= captured)
    markets        TEXT,           -- JSON list of ISO country codes the document itself says it
                                   -- covers (e.g. ["US"]); NULL = scope not recorded
    markets_evidence TEXT          -- verbatim words from the document that state that scope
);
CREATE TABLE registrants (
    institution_id TEXT, cik TEXT,   -- cik without leading zeros
    adviser TEXT, adviser_name TEXT, adviser_source TEXT, adviser_verified TEXT,
    rules TEXT,                      -- JSON: the normalised key rules (see normalize_rules)
    PRIMARY KEY (institution_id, cik)
);
CREATE TABLE adviser_scope (         -- ONLY multi-group institutions have rows
    institution_id TEXT, adviser TEXT,   -- every group key (votes and documents); 'unlabelled'
    PRIMARY KEY (institution_id, adviser)
);
CREATE TABLE scope_notes (institution_id TEXT, seq INTEGER, note TEXT);
CREATE TABLE policy_sentences (
    sentence_id INTEGER PRIMARY KEY,
    commitment_id INTEGER, institution_id TEXT, seq INTEGER, text TEXT, norm TEXT
);
CREATE INDEX ix_s_commit ON policy_sentences(commitment_id);
CREATE TABLE policy_fragments (      -- pieces too short to be a policy_sentences row: headings, page
    commitment_id INTEGER, before_seq INTEGER, text TEXT,     -- numbers, and "Not in the US."
    PRIMARY KEY (commitment_id, before_seq)
);
CREATE VIRTUAL TABLE policy_fts USING fts5(text, content='');
"""

_WS = re.compile(r"\s+")
_SPLIT = re.compile(r"(?<=[.;:?!])\d{0,3}\s+(?=[A-Z(“\"])")
_TRANS = str.maketrans({"’": "'", "‘": "'", "“": '"', "”": '"', "–": "-", "—": "-",
                        " ": " ", "­": "", "\x08": "."})
_STOP = {"shareholder", "stockholder", "proposal", "regarding", "report", "on", "the", "a",
         "an", "of", "to", "and", "for", "in", "re", "requesting", "request", "adopt",
         "approve", "sh", "shp", "company", "that", "its", "with", "by", "at", "from"}


def norm(text: str) -> str:
    """Canonical form for comparing text across captures and against quotes:
    typographic variants folded, whitespace collapsed, lower-cased."""
    return _WS.sub(" ", (text or "").translate(_TRANS)).strip().lower()


# Softer boundaries inside an over-long chunk. Whitespace is already collapsed by the
# time we split, so "a run of 2+ spaces" cannot survive and is not a boundary here.
_SOFT = re.compile(r"\s(?=[•▪●◦‣-]\s)")
SENT_MAX, SENT_MIN, SENT_OVERLAP = 900, 30, 200


def _cut(piece: str) -> list[str]:
    """Cut at whitespace into pieces <= SENT_MAX, neighbours sharing >= SENT_OVERLAP
    characters, so any quote up to SENT_OVERLAP long lies wholly inside one piece."""
    out, start, n = [], 0, len(piece)
    while True:
        end = min(start + SENT_MAX, n)
        if end < n:
            sp = piece.rfind(" ", start + SENT_OVERLAP + 1, end)
            end = sp if sp > 0 else end
        out.append(piece[start:end].strip())
        if end >= n:
            return out
        sp = piece.rfind(" ", start + 1, end - SENT_OVERLAP + 1)
        start = sp + 1 if sp > start else end - SENT_OVERLAP


def sentences(text: str) -> list[str]:
    return split_text(text)[0]


def split_text(text: str) -> tuple[list[str], dict[int, str]]:
    """(sentences of SENT_MIN..SENT_MAX characters, {i: the shorter pieces before sentence i}).
    A chunk over the maximum is split, never dropped: at bullets first (packed back up to the
    maximum), then at whitespace with overlap. Absence checks and quotations rely on no wording
    being lost: "This no longer applies." is short and turns the sentence before it round."""
    flat = _WS.sub(" ", (text or "").translate(_TRANS)).strip()
    out: list[str] = []
    short: dict[int, str] = {}
    for chunk in _SPLIT.split(flat):
        chunk = chunk.strip()
        if len(chunk) <= SENT_MAX:
            pieces = [chunk]
        else:
            pieces, cur = [], ""
            for soft in _SOFT.split(chunk):
                if cur and len(cur) + 1 + len(soft) > SENT_MAX:
                    pieces.append(cur)
                    cur = ""
                cur = f"{cur} {soft}" if cur else soft
            pieces.append(cur)
            pieces = [q for p in pieces for q in (_cut(p) if len(p) > SENT_MAX else [p])]
        for p in pieces:
            if len(p) >= SENT_MIN:
                out.append(p)
            elif p:
                short[len(out)] = f"{short.get(len(out), '')} {p}".strip()
    return out, short


def diff_key(sentence: str) -> str:
    """Comparison key for diffing two versions: digits and punctuation dropped,
    so a renumbered footnote or page furniture is not reported as an edit."""
    return re.sub(r"[\d\W_]+", " ", norm(sentence)).strip()


READABLE_MIN = 5      # sentences; below this a capture is an empty shell, not a policy
GAP_DAYS = 450        # managers revise annually; longer than this is a hole in the archive
SQL_SECONDS, SQL_MAX_BYTES = 20, 2_000_000      # one question by `sql` cannot take the machine


def _ballot_key(cusip: str, issuer: str, date: str, desc: str) -> str:
    """Identify the same proposal across managers. Each filer words the item
    slightly differently, so the key uses the company, the meeting date and the
    description's significant words — deliberately strict: a miss leaves a
    proposal unmatched (fewer comparisons), which is recoverable; a false merge
    would compare votes on two different proposals, which is not."""
    toks = _ballot_tokens(desc)
    who = (cusip or "").strip().upper() or re.sub(r"[^a-z0-9]", "", (issuer or "").lower())[:24]
    # ALL significant words, no cap: a cap kept only the first 14 alphabetically, so two
    # items differing in a name or subject beyond them (director "Paula Poskon" vs
    # "Steven Vick") shared a key. Variants are re-joined by _merge_ballot_keys instead.
    return f"{who}|{date}|{' '.join(sorted(toks))}"


BALLOT_DAYS = 7           # meeting-date drift tolerated when two keys are merged
BALLOT_MIN_SHARED = 7     # shared significant words at least (a short title never merges) ...
# ... and the two word sets differ by ONE extra word, alphabetic and 3+ letters ("Annually").
# A substituted word is a different item (a director's name, a report's subject), and a
# lone digit or fragment ("nd", "s", an item number) is no evidence of a variant.


_NOISE = {"quot", "amp", "apos", "nbsp", "lt", "gt", "x000d", "x000a"}   # HTML/XML residue


def _ballot_tokens(desc: str) -> frozenset:
    return frozenset(t for t in re.findall(r"[a-z0-9]+", (desc or "").lower())
                     if t not in _STOP and t not in _NOISE)


def _days_apart(a: str, b: str) -> int | None:
    try:
        return abs((date.fromisoformat(a) - date.fromisoformat(b)).days)
    except ValueError:
        return None


def _merge_ballot_keys(items: list[dict]) -> dict[str, str]:
    """Map each base ballot key to the key its cluster is known by. `items` carry
    key, who (CUSIP or issuer), date, tokens (ALL significant words, as the key),
    rollback, owners (set of (institution, adviser) that filed it).

    Two keys merge only when ALL hold: same company; meeting dates equal or within
    BALLOT_DAYS (an adjourned meeting, a date typed off by a day); opposite-direction
    flag equal; the word sets share at least BALLOT_MIN_SHARED words and differ by at most one extra
    alphabetic word (never a substituted word); and no manager+adviser filed both — a manager that voted both items proves they are two items. Each key is
    compared with the cluster's first key only (sorted order), so similarity never chains.
    A miss leaves a proposal unmatched (recoverable); a false merge would compare votes
    on two different proposals (not)."""
    by_key: dict[str, dict] = {}
    for it in items:
        k = by_key.setdefault(it["key"], {**it, "owners": set(it["owners"])})
        k["owners"] |= set(it["owners"])
    by_who: dict[str, list] = defaultdict(list)
    for it in by_key.values():
        if it["who"] and it["tokens"]:
            by_who[it["who"]].append(it)
    canon: dict[str, str] = {k: k for k in by_key}
    for group in by_who.values():
        clusters: list[list[dict]] = []
        for it in sorted(group, key=lambda x: x["key"]):
            for cl in clusters:
                rep = cl[0]
                gap = _days_apart(rep["date"], it["date"]) if rep["date"] != it["date"] else 0
                if gap is None or gap > BALLOT_DAYS or rep["rollback"] != it["rollback"]:
                    continue
                diff = rep["tokens"] ^ it["tokens"]
                if (len(rep["tokens"] & it["tokens"]) < BALLOT_MIN_SHARED or len(diff) > 1
                        or any(not (t.isalpha() and len(t) >= 3) for t in diff)):
                    continue
                if any(m["owners"] & it["owners"] for m in cl):
                    continue                # one manager filed both: two items
                cl.append(it)
                canon[it["key"]] = rep["key"]
                break
            else:
                clusters.append([it])
    return canon


MIXED_BASIS = "MIXED WEIGHT BASIS"
LEGACY_UNCATEGORISED = (
    "The 2022-23 season (meetings before 2023-07-01) is read from text filings that print no "
    "N-PX category, so those meetings are not categorised and cannot appear in this tool: "
    "its 2022 and 2023 figures undercount or omit that season, and a year-to-year change "
    "that crosses 2023-07-01 reflects coverage, not behaviour.")
SPLIT_FLOOR = 0.05    # the minority side must carry at least this share to be a split


def position_from_shares(for_: float, against: float, abstain: float) -> str:
    """A manager's position on one proposal, weighted by SHARES (or by lines where no share
    counts were filed). Funds routinely file a sliver the other way, so one answer is the
    position when all other answers together stay under 5%; otherwise it is SPLIT. Shares
    that abstained count: 289,272 abstaining and 127 FOR is an ABSTAIN, not a FOR."""
    total = for_ + against + abstain
    if total <= 0:
        return "NONE"
    # "at least 5%" makes a split: a minority of exactly SPLIT_FLOOR is SPLIT
    for answer, size in (("FOR", for_), ("AGAINST", against), ("ABSTAIN", abstain)):
        if (total - size) / total < SPLIT_FLOOR:
            return answer
    return "SPLIT"


_ROLLBACK_EXTRA = re.compile(
    r"\b(remove|drop|rescind|revisit|reconsider|eliminate)\b.{0,70}"
    r"\b(emissions?|ghg|greenhouse|climate|net[\s-]?zero|decarboni[sz]ation)\b", re.IGNORECASE)
# Anti-ESG climate "cost framing" (c4 d): proposals (NCPPR's NextEra 'Net Zero Business
# Performance Risks', 'Costs and Benefits of ... GHG Emissions Reduction Plans') that ask the
# company to weigh its emission-reduction policy as a cost. Three narrow patterns, each
# checked against every proposal wording in the live engine: no pro-climate title matches.
_CLIMATE = r"(?:emissions?|ghg|greenhouse|climate|net[\s-]?zero|decarboni[sz]ation)"
_ROLLBACK_COST = re.compile(
    r"\bnet[\s-]?zero\s+bus\w*\s+performance\s+risks?\b"
    r"|\bcosts?\s+(?:and|&)\s+benefits?\b[^.]{0,60}\b" + _CLIMATE
    + r"|\baggressive\s+(?:emissions?|ghg|climate|net[\s-]?zero)"
    # 'Assess and Report on Financial Risks and Costs of Climate Commitments': the COST of
    # the commitments, not a report on climate risk or on their impact.
    r"|\bcosts?\s+of\s+(?:[\w'’]+\s+){0,3}?(?:climate|net[\s-]?zero|emissions?|ghg)\s+"
    r"(?:commitments?|goals?|targets?|pledges?)\b", re.IGNORECASE)
# Anti-DEI rollback wording the shared detector misses (ROADMAP h3). Scoped to the
# DEI acronym / "diversity, equity" so a pro-diversity title never matches.
_DEI = r"(?:\bd\.?e\.?i\b\.?|diversity[,\s]+equity)"
_ROLLBACK_DEI = re.compile(
    r"\b(?:remov\w*|abolish\w*|eliminat\w*|end(?:ing)?|cease|ceasing|rescind\w*)\b[^.]{0,40}?"
    + _DEI + r"|cost[\s-]?benefit\s+analysis\s+of\s+" + _DEI
    + r"|" + _DEI + r"\s+risks?\b", re.IGNORECASE)
# Requests that name a theme in order to question it, or whose title does not say which
# side they are on. Counting them as support for the theme would turn a vote around.
_ROLLBACK_OTHER = re.compile(
    r"\bcorporate\s+equality\s+index\b"          # every such proposal asks to leave it
    r"|\bhumanitarian\s+risks?\s+due\s+to\s+climate"
    r"|\b(?:ghg|emissions?)\s+reduction\s+policies\s+and\s+their\s+impact\s+on\s+revenue"
    r"|\breturn\s+on\s+investment\s+(?:of|from|in)\s+(?:[\w'’]+\s+){0,3}?(?:emissions?|ghg|climate|net[\s-]?zero)"
    r"|\badditional\s+carbon\s+capture\s+and\s+storage\s+and\s+emissions\s+report\b"   # Exxon Mobil, 2023
    r"|\bcongruen\w+\s+of\s+security\b[^.]{0,40}\bclimate"
    r"|\bimpact\s+of\s+climate\s+commitments?\b"
    r"|\bdonat\w+\b[^.]{0,60}\bto\s+facilitate\s+lobbying\b", re.IGNORECASE)   # Evolution AB, 2025: "Donate SEK 1 Billion"
_NOT_ROLLBACK = re.compile(
    r"\bclimate\b.{0,25}\brisks?\b.{0,25}\b(retirement|401|pension|beneficiar)", re.IGNORECASE)


def is_rollback(description: str) -> bool:
    """Does the proposal ask to ROLL BACK the theme it names? Extends the shared
    detector with wordings it misses and one it gets backwards: a proposal asking
    a company to report climate risk in its retirement plan is a pro-climate ask."""
    if _NOT_ROLLBACK.search(description or ""):
        return False
    return bool(proposal_is_oppositional(description or "")
                or _ROLLBACK_EXTRA.search(description or "")
                or _ROLLBACK_COST.search(description or "")
                or _ROLLBACK_DEI.search(description or "")
                or _ROLLBACK_OTHER.search(description or ""))


USUAL_SUPPORT = 0.6       # a "usual supporter" votes for at least this share of a theme's proposals
USUAL_MIN = 20            # ... of at least so many (50 when all themes are taken together)
UNCLEAR_BELOW = 0.2       # an item that fewer of them back than this is not counted as support
SAME_ITEM = 0.75          # share of words in common that makes two titles of one meeting one item
# Titles both sides have used for opposite requests: they count only if most usual supporters agreed.
_TWO_SIDED = re.compile(r"\bfinancial\s+statement\s+assumptions?\b"
                        r"|\bcongruen\w+\b.*\bhuman\s+rights\b", re.IGNORECASE | re.DOTALL)


# Titles that say themselves that they ask for more. They count however few backed them:
# leaving them out because they were unpopular would make every manager look better.
_ASKS_FOR_MORE = re.compile(
    r"\bin line with the paris agreement\b|\bparis agreement goals?\b|\bparis[- ]aligned\b"
    r"|\bfinanced deforestation\b|\b(?:disclos\w+|report\w*|targets?)\b.{0,40}\bscope 3\b"
    r"|\bscope 3\b.{0,40}\btargets?\b|\bclimate action plan:"
    r"|\bjust transition\b|\babsolute (?:greenhouse gas|ghg)\b|\breduc\w+ (?:of )?(?:absolute )?(?:greenhouse gas|ghg) emissions\b"
    r"|\bsay on climate\b|\bpaid sick\b|\bfreedom of association\b", re.IGNORECASE | re.DOTALL)
_QUESTIONS = re.compile(r"\b(?:audit|costs?|risks?|benefits?|burdens?|impact|necessity|revenue)\b", re.IGNORECASE)


def _one_item(group: list[dict]) -> list[list[dict]]:
    """Ballots of one meeting and theme, parted into items: one title is spelled in many ways
    ("AI-driven", misprinted "Al-driven"), and all of them must share one answer. Two titles
    that one voter filed side by side are two items."""
    by_key: dict[str, list[dict]] = defaultdict(list)
    for b in group:
        by_key[b["key"]].append(b)
    out: list[tuple[set, set, list]] = []
    for key, bs in sorted(by_key.items()):
        words, voters = set(key.rsplit("|", 1)[-1].split()), {b["voter"] for b in bs}
        for w, v, held in out:
            if words and len(words & w) / len(words | w) >= SAME_ITEM and not voters & v:
                held += bs
                v |= voters
                break
        else:
            out.append((words, voters, list(bs)))
    return [held for _, _, held in out]


def ballot_to_judge(pid, voter, position, themes, title, cusip, issuer, day, key) -> dict:
    """One themed proposal decision, in the shape `unclear_directions` reads."""
    title = title or ""
    return {"id": pid, "voter": voter, "position": position, "themes": themes.strip(",").split(","),
            "rollback": is_rollback(title), "two_sided": bool(_TWO_SIDED.search(title)),
            "asks": bool(_ASKS_FOR_MORE.search(title) and not _QUESTIONS.search(title)),
            "company": _issuer_code(cusip) or issuer, "date": day, "key": key}


def unclear_directions(ballots: list[dict]) -> set:
    """Ids of ballots whose title names a theme although the item did not ask for more of it.

    A title can hide the direction: "Civil Rights Audit" (UPS, 2023) and "Audit of Climate
    Transition Policies" (Wells Fargo, 2024) came from opponents of those causes. Read by
    title alone, 518 votes against such items counted as votes against the cause. So the
    title is checked against the managers that usually support the theme (or all themes):
    where at least three of them voted and fewer than one in five was for, the direction is
    unclear. Another wording at the same meeting on the same theme that too few of them
    voted on is unclear too. The manager whose record is asked for gets the benefit: leaving
    out a real request never counts against it. A title that says plainly that it asks for more
    is never unclear.

    `ballots`: {id, voter, position, themes, rollback, two_sided, asks, company, date, key}."""
    tally: dict[tuple, list[int]] = defaultdict(lambda: [0, 0])
    for b in ballots:
        if not b["rollback"] and b["position"] in ("FOR", "AGAINST"):
            for t in b["themes"]:
                for scope in (t, "*"):
                    tally[(scope, b["voter"])][b["position"] == "FOR"] += 1
    usual = {k for k, (no, yes) in tally.items()
             if no + yes >= (50 if k[0] == "*" else USUAL_MIN)
             and yes / (no + yes) >= USUAL_SUPPORT}
    items: dict[tuple, list[dict]] = defaultdict(list)
    for b in ballots:
        for t in b["themes"]:
            items[(b["company"], b["date"], t)].append(b)
    doubtful, unjudged = set(), []
    out = set()
    for company, day, t, group in ((*k, g) for k, bs in items.items() for g in _one_item(bs)):
        votes = [b["position"] == "FOR" for b in group if b["position"] in ("FOR", "AGAINST")
                 and ((t, b["voter"]) in usual or ("*", b["voter"]) in usual)]
        two_sided = any(b["two_sided"] for b in group)
        if group[0]["rollback"]:
            doubtful.add((company, day, t))
        elif any(b["asks"] for b in group):
            continue
        elif len(votes) < 3 and not two_sided:
            unjudged.append(((company, day, t), group))
        elif len(votes) < 3 or sum(votes) / len(votes) < (0.5 if two_sided else UNCLEAR_BELOW):
            doubtful.add((company, day, t))
            out |= {b["id"] for b in group}
    for meeting, group in unjudged:
        if meeting in doubtful:
            out |= {b["id"] for b in group}
    return out


def _iso(value, name: str) -> str | None:
    """A date argument, or a refusal. A malformed or empty date must never be
    silently dropped: the answer would cover a different period than asked."""
    if value is None:
        return None
    v = str(value)
    try:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", v):
            raise ValueError
        date.fromisoformat(v)
    except ValueError:
        raise ValueError(f"`{name}` must be one ISO date YYYY-MM-DD, got {value!r}") from None
    return v


_CODE = re.compile(r"[A-Z]{2}")
# the 249 officially assigned ISO 3166-1 alpha-2 codes
ISO_3166_ALPHA2 = frozenset({
    "AD", "AE", "AF", "AG", "AI", "AL", "AM", "AO", "AQ", "AR", "AS", "AT", "AU", "AW", "AX",
    "AZ", "BA", "BB", "BD", "BE", "BF", "BG", "BH", "BI", "BJ", "BL", "BM", "BN", "BO", "BQ",
    "BR", "BS", "BT", "BV", "BW", "BY", "BZ", "CA", "CC", "CD", "CF", "CG", "CH", "CI", "CK",
    "CL", "CM", "CN", "CO", "CR", "CU", "CV", "CW", "CX", "CY", "CZ", "DE", "DJ", "DK", "DM",
    "DO", "DZ", "EC", "EE", "EG", "EH", "ER", "ES", "ET", "FI", "FJ", "FK", "FM", "FO", "FR",
    "GA", "GB", "GD", "GE", "GF", "GG", "GH", "GI", "GL", "GM", "GN", "GP", "GQ", "GR", "GS",
    "GT", "GU", "GW", "GY", "HK", "HM", "HN", "HR", "HT", "HU", "ID", "IE", "IL", "IM", "IN",
    "IO", "IQ", "IR", "IS", "IT", "JE", "JM", "JO", "JP", "KE", "KG", "KH", "KI", "KM", "KN",
    "KP", "KR", "KW", "KY", "KZ", "LA", "LB", "LC", "LI", "LK", "LR", "LS", "LT", "LU", "LV",
    "LY", "MA", "MC", "MD", "ME", "MF", "MG", "MH", "MK", "ML", "MM", "MN", "MO", "MP", "MQ",
    "MR", "MS", "MT", "MU", "MV", "MW", "MX", "MY", "MZ", "NA", "NC", "NE", "NF", "NG", "NI",
    "NL", "NO", "NP", "NR", "NU", "NZ", "OM", "PA", "PE", "PF", "PG", "PH", "PK", "PL", "PM",
    "PN", "PR", "PS", "PT", "PW", "PY", "QA", "RE", "RO", "RS", "RU", "RW", "SA", "SB", "SC",
    "SD", "SE", "SG", "SH", "SI", "SJ", "SK", "SL", "SM", "SN", "SO", "SR", "SS", "ST", "SV",
    "SX", "SY", "SZ", "TC", "TD", "TF", "TG", "TH", "TJ", "TK", "TL", "TM", "TN", "TO", "TR",
    "TT", "TV", "TW", "TZ", "UA", "UG", "UM", "US", "UY", "UZ", "VA", "VC", "VE", "VG", "VI",
    "VN", "VU", "WF", "WS", "YE", "YT", "ZA", "ZM", "ZW",
})      # the 249 officially assigned ISO 3166-1 alpha-2 codes


def isin_country(isins) -> str | None:
    """The country code that issued an item's ISIN, or None. `isins` are the raw
    ISINs of every fund line grouped into one item: blanks are ignored, but a
    malformed prefix (or one that is no ISO 3166-1 country, like the
    Eurobond XS or EU), or two different prefixes, make the item unknown. A wrong
    country would put a company in the wrong market; an unknown one only leaves
    it out of country filters (and is counted there)."""
    seen = set()
    for raw in isins:
        v = (raw or "").strip().upper()
        if not v:
            continue
        seen.add(v[:2] if v[:2] in ISO_3166_ALPHA2 else None)
    return seen.pop() if len(seen) == 1 and None not in seen else None


def _version_markets(v) -> list[str] | None:
    """The market scope a policy version's document states about itself (config
    `markets`, kept as JSON in policy_versions), or None = not recorded."""
    raw = v["markets"]
    return json.loads(raw) if raw else None


def _in_markets(row, markets: list[str]) -> bool:
    """Is this proposal in the market a document covers? By the ISIN country when known.
    When it is not, ONLY for a ["US"] scope: a digit-first CUSIP counts, because those are
    US or Canadian issuers (so this can over-count Canada). A letter-first CUSIP (CINS,
    non-US) or no CUSIP is out: precision beats recall."""
    c = row["isin_country"]
    if c:
        return c in markets
    cusip = (row["cusip"] or "").strip()
    return markets == ["US"] and cusip[:1].isdigit()


def _scope_notes(scoped: set, unscoped: set) -> list[str]:
    notes = []
    if scoped:
        notes.append(
            "A document that states its own market scope (`markets`, with the quote in "
            "policy_versions.markets_evidence) is set only against proposals whose ISIN "
            "country is in that scope; `out_of_scope` counts the proposals left out of that "
            "window and `unknown_country` those with no usable ISIN country.")
        if ("US",) in scoped:
            notes.append(
                "For a US-only scope, a proposal with no ISIN country counts when its CUSIP "
                "starts with a digit (a digit-first CUSIP is a US or Canadian issuer, so "
                "Canadian companies can be counted); a letter-first CUSIP or no CUSIP is "
                "excluded.")
    if unscoped:
        notes.append("this document's market scope is not recorded; votes in all markets are "
                     f"counted ({', '.join(sorted(unscoped))}).")
    return notes


def _country(value) -> tuple[str, list[str]] | None:
    """A `country` argument as (SQL condition on isin_country, params), or a
    refusal. One code (`US`), a comma list (`US,CA`) or `non-US`. Never
    silently widened: an unrecognised value would answer a different question."""
    if value is None:
        return None
    v = str(value).strip().upper()
    if v == "NON-US":
        return "d.isin_country IS NOT NULL AND d.isin_country != 'US'", []
    codes = v.split(",")
    if not all(_CODE.fullmatch(c) for c in codes):
        raise ValueError(f"`country` must be one two-letter code (US), a comma list (US,CA) "
                         f"or non-US, got {value!r}")
    return f"d.isin_country IN ({','.join('?' * len(codes))})", codes


def _registry_names(institution_id: str) -> dict[str, str]:
    """CIK (no leading zeros) -> registrant name from the `npx_ciks` entries in
    config/institutions.yaml: the only place registrant names live."""
    from . import registry
    try:
        entries = registry.load().get(institution_id, {}).get("npx_ciks") or []
    except (OSError, KeyError, AttributeError):
        return {}
    return {str(e["cik"]).lstrip("0"): e["name"] for e in entries
            if e.get("cik") and e.get("name")}


def adviser_key(entry: dict) -> str | None:
    """The short key naming WHO votes a registrant's shares (or whose policy a
    document is). Only an explicit `adviser_key` counts: the free-text `adviser`
    label is documentation, and two spellings of it must never split a group.
    None = not on record."""
    k = entry.get("adviser_key")
    return str(k).strip() or None if k else None


_ISO_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")


def _rule_list(spec) -> list[tuple]:
    """[(key, from, until)] from one rule dict or a list of them; bounds are
    inclusive ISO days (YAML may hand us date objects), either may be absent."""
    out = []
    for r in ([spec] if isinstance(spec, dict) else spec or []):
        k = adviser_key(r) if isinstance(r, dict) else None
        if not k and isinstance(r, dict) and r.get("key"):
            k = str(r["key"]).strip() or None
        if k:
            out.append((k, str(r["from"]) if r.get("from") else None,
                        str(r["until"]) if r.get("until") else None))
    return out


_ISSUER = re.compile(r"[0-9A-Z]{6}|[A-Z]{2}[0-9A-Z]{9}[0-9]")


def _six(code) -> str:
    """The six signs that name a company, from a CUSIP or from an ISIN of the United States or Canada
    (which holds the CUSIP); another ISIN stays whole."""
    c = str(code or "").strip().upper()
    if len(c) == 12 and c[:2].isalpha():
        return c[2:8] if c[:2] in ("US", "CA") else c
    return c[:6] if len(c) in (6, 8, 9) else c


def normalize_rules(entry: dict) -> dict:
    """The registrant's key rules, as plain data (stored in the engine so query
    time resolves exactly as build time did). Resolution order, per vote line: issuer rule
    (`issuer_adviser`: one voter for the shares of certain companies, in all funds) -> series
    rule matching the meeting date -> registrant history -> default."""
    return {"default": adviser_key(entry),
            "issuers": [[*_rule_list(r)[0], sorted({_six(c) for c in r["issuers"]})]
                        for r in entry.get("issuer_adviser") or []],
            "history": _rule_list(entry.get("adviser_key_history")),
            "series": {str(sid).strip().upper(): _rule_list(spec)
                       for sid, spec in (entry.get("series_adviser") or {}).items()}}


def _valid_day(md) -> str | None:
    """`md` if it is a real ISO calendar day, else None."""
    if isinstance(md, str) and _ISO_DAY.fullmatch(md):
        try:
            date.fromisoformat(md)
            return md
        except ValueError:
            return None
    return None


def resolve_key(rules: dict | None, series, md, cusip=None, isin=None) -> str | None:
    """The adviser group of one vote line. `md` is the ISO meeting date; `cusip` and `isin` name
    the company, for registrants whose voter depends on it (State Street and banks). A line
    whose date does not parse cannot be placed in a dated rule's window: where
    the series or the registrant has ANY dated rule it resolves to UNDATED (its
    own group, never paired with a policy) rather than falling to the default,
    which would be a guess about who voted it."""
    if not rules:
        return None
    day = _valid_day(md)

    def pick(lst):
        for k, lo, hi in lst:
            if lo is None and hi is None:
                return k
            if day and (lo is None or day >= lo) and (hi is None or day <= hi):
                return k
        return None

    def undated(lst):
        return not day and any(lo or hi for _k, lo, hi in lst)
    series_rules = rules["series"].get((series or "").strip().upper(), [])
    mine = {_six((cusip or "").strip()[:9]), _six(isin), (isin or "").strip().upper()} if rules.get("issuers") else ()
    issuer_rules = [r[:3] for r in rules.get("issuers") or [] if not mine.isdisjoint(r[3])]
    for lst in (issuer_rules, series_rules, rules["history"]):
        hit = pick(lst)
        if hit:
            return hit
        if undated(lst):
            return UNDATED
    return rules["default"]


def validate_rules(rules: dict, where: str) -> None:
    """Refuse a rule set that would resolve ambiguously: bounds must be ISO
    calendar days, `from` <= `until`, and no two rules of one list may cover the
    same day (the first would silently win). `where` names the registrant or
    document in the error."""
    for c in {c for r in rules.get("issuers") or [] for c in r[3]}:
        if not _ISSUER.fullmatch(c):
            raise ValueError(f"{where}, issuer {c!r}: name a company by the first six signs of its CUSIP or by its ISIN")
    lists = [("adviser_key_history", rules["history"])] + [
        (f"issuer {c}", [r[:3] for r in rules["issuers"] if c in r[3]])
        for c in {c for r in rules.get("issuers") or [] for c in r[3]}] + [
        (f"series {sid}", lst) for sid, lst in rules["series"].items()]
    for name, lst in lists:
        spans = []
        for k, lo, hi in lst:
            for label, v in (("from", lo), ("until", hi)):
                if v is not None and _valid_day(v) is None:
                    raise ValueError(f"{where}, {name}: `{label}` of rule {k!r} must be an "
                                     f"ISO date YYYY-MM-DD, got {v!r}")
            if lo and hi and lo > hi:
                raise ValueError(f"{where}, {name}: rule {k!r} has from {lo} after until {hi} "
                                 "(it would cover no day; `from` must be before `until`)")
            spans.append((lo or "0000-00-00", hi or "9999-12-31", k))
        spans.sort()
        for (_a, hi1, k1), (lo2, _b, k2) in zip(spans, spans[1:], strict=False):
            if lo2 <= hi1:
                raise ValueError(f"{where}, {name}: rules {k1!r} and {k2!r} overlap "
                                 f"(both cover {lo2}): the first would silently win")


def rule_keys(rules: dict | None) -> set[str]:
    """Every key a registrant can resolve to."""
    if not rules:
        return set()
    return ({rules["default"]} - {None}) | {k for k, *_ in rules["history"] + (rules.get("issuers") or [])} | {
        k for lst in rules["series"].values() for k, *_ in lst}


AUTHORED_LAG_DAYS = 30   # authored this long before first capture: a stretch the archive lacks


def _reigns(versions: list) -> list[dict]:
    """The versions of ONE document that took the place of the one before, oldest first, each with
    `until` (None: still the newest). An edition written before one already public never does: GMO's
    old address went on showing the text of 2025 after that of 2026 was out. An unreadable one does
    only if it carries a newer date of its own (Principal, 2025-05-20): from then on it is not known
    what the policy said. Without one it may be a failed download."""
    out: list[dict] = []
    newest = ""
    for v in sorted((dict(v) for v in versions), key=lambda v: (v["captured"], v["commitment_id"])):
        written = (v["authored"] or "")[:10]
        written = written if _valid_day(written) else ""
        if written and written < newest or v["n_sentences"] < READABLE_MIN and not written > newest:
            continue
        newest = max(newest, written)
        if out:
            out[-1]["until"] = v["captured"]
        out.append({**v, "until": None})
    return out


def _by_document(versions) -> dict[str, list]:
    out: dict[str, list] = defaultdict(list)
    for v in versions:
        out[v["doc_label"]].append(v)
    return out


def _authored_gap(v) -> str | None:
    """Caveat for a version whose manager-authored date is more than
    AUTHORED_LAG_DAYS before the day it was first captured: the text may have
    governed votes cast in between, and no archived text covers them."""
    a, c = (v["authored"] or "")[:10], v["captured"] or ""
    if not (_valid_day(a) and _valid_day(c)):
        return None
    days = (date.fromisoformat(c) - date.fromisoformat(a)).days
    if days <= AUTHORED_LAG_DAYS:
        return None
    return (f"{v['doc_label']} (adviser {v['adviser'] or 'n/a'}) was authored {a} but first "
            f"captured {c} ({days} days later): the wording may have been in force before "
            f"{c}, and votes between {a} and {c} are not covered by an archived text.")


def _norm_cik(cik) -> str:
    return str(cik or "").strip().lstrip("0")


UNLABELLED = "unlabelled"
UNDATED = "UNDATED"     # a vote line whose meeting date cannot place it in a dated rule
EXTERNAL = "EXTERNAL"   # series advised by an outside manager: no archived policy governs it
# Adviser keys that are catch-all buckets, not a manager (shared with screens.CATCH_ALL).
CATCH_ALL = frozenset({"UNRESOLVED", EXTERNAL, UNLABELLED, UNDATED})


def _ro(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


# --------------------------------------------------------------------- build

# How a say-on-pay FREQUENCY ballot is answered (how often to hold the vote). These
# are choices among periods, not for/against, so such items are kept apart.
_FREQ_VOTES = frozenset({"ONE YEAR", "1 YEAR", "TWO YEARS", "2 YEARS", "THREE YEARS",
                         "3 YEARS", "1.0", "2.0", "3.0"})
_FREQ_DESC = re.compile(r"frequen|how often|every\s+((one|1|two|2|three|3)\s*(\(\d\)\s*)?)?years?\b"
                        r"|every\s+(one|1)\s*,\s*(two|2)\s*,?\s*or\s+(three|3)", re.IGNORECASE)


# Payments promised to managers when the company is sold: put to a vote together with the
# merger, opposed twice as often as a year's pay.
_MERGER_PAY = re.compile(r"golden\s+parachute|\bmergers?\b|change\s+(?:in|of)\s+control|\bacquisition\b"
                        r"|\b(?:will|may)\s+(?:or\s+may\s+)?(?:become\s+payable|be\s+paid\s+or\s+become\s+payable)\b"
                        r"|\b(?:in\s+connection\s+with|relat(?:ing|ed)\s+to)\s+(?:the\s+)?(?:proposed\s+)?(?:transactions?|sale)\b",
                         re.IGNORECASE)


def shared_trusts(institutions: dict) -> dict[tuple[str, str], set[str]]:
    """{(institution, CIK): the series that are its own} for trusts other firms' funds also file
    under (`shared_trust` in the registry)."""
    return {(iid, _norm_cik(e["cik"])): set(e.get("series_adviser") or {})
            for iid, inst in institutions.items() for e in inst.get("npx_ciks") or []
            if e.get("shared_trust") and e.get("cik")}


def foreign_fund(shared: dict, iid: str, cik: str, series: str | None) -> bool:
    """Whether a line of a shared trust is another firm's: 5,266 of the 5,787 decisions once
    shown as GQG's were cast for funds of nine other managers."""
    own = shared.get((iid, _norm_cik(cik)))
    return own is not None and (series or "") not in own


def _shifted_filings(ballots: list[tuple]) -> list[str]:
    """Filings that give another date than the meeting's, as Federated Hermes did in 2024
    (0001623632-24-001418 holds record dates, so 515 votes counted twice). Such a filing dates
    the meetings of five or more companies, and most of its own, 10 to 95 days before the day
    three or more other managers give, a day nobody else but its own manager names.
    `ballots`: (accession, institution, issuer code, meeting date)."""
    days: dict[str, dict[str, set]] = defaultdict(lambda: defaultdict(set))
    filed: dict[str, set] = defaultdict(set)
    for acc, iid, who, day in ballots:
        if who and _valid_day(day):
            days[who][day].add(iid)
            filed[acc].add((iid, who, day))
    out = []
    for acc, meetings in filed.items():
        wrong = known = 0
        for iid, who, day in meetings:
            others = {d: len(m - {iid}) for d, m in days[who].items()}
            later = any(n >= 3 and 10 <= (_days_apart(d, day) or 0) <= 95 and d > day
                        for d, n in others.items())
            known += others.get(day, 0) > 0 or later
            wrong += later and not others.get(day, 0)
        if wrong >= 5 and wrong > known / 2:
            out.append(acc)
    return sorted(out)


# Items that only management puts to the vote at a US company: the auditor and the yearly vote on pay.
_MANAGEMENT_ITEM = re.compile(
    r"\b(?:ratif\w+|appoint\w*)\b.{0,120}\b(?:auditors?|account(?:ants?|ing)|llp)\b"
    r"|\badvisory\b.{0,60}\b(?:compensation|named executive|say[- ]on[- ]pay)\b", re.IGNORECASE | re.DOTALL)


def _mislabelled_filings(items: list[tuple]) -> list[str]:
    """Filings that call management's items shareholder proposals, as JPMorgan's second amendment
    of 2026 did (0001193125-26-375638): 23% of its US "shareholder proposals" are votes on auditors
    and pay, in every other filing at most 3%. Named above 10% of at least 20 items. Nominees are no
    sign: a contested election has them too. `items`: (accession, country, title) per decision."""
    seen: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for acc, country, title in items:
        if country == "US":
            seen[acc][0] += 1
            seen[acc][1] += bool(_MANAGEMENT_ITEM.search(title or ""))
    return sorted(acc for acc, (n, wrong) in seen.items() if n >= 20 and wrong > n / 10)


_RIVAL = re.compile(
    r"\bdissident\b|\bnominees?\b.{0,40}\bopposed by\b|\bopposed\b.{0,40}\bnominees?\b"
    r"|\bopposed by the (?:company|board)\b|\b(?:share|stock)holder nominee|\bopposition nominee"
    r"|\bnominees? of (?:the |a )?(?:dissident|(?:share|stock)holder)"
    r"|\bnot (?:recommended|endorsed) by (?:the )?(?:company|board)\b", re.IGNORECASE)
# A shareholder that only campaigns against the company's own nominee puts nobody up: Harley-Davidson 2025.
_OWN_NOMINEE = re.compile(r"\b(?:company|board|management)(?:['’]s)?\s+nominees?\b.{0,40}\bopposed by\b"
                          r"(?!\s*(?:the )?(?:company|board))", re.IGNORECASE)
# A ballot line that fills or empties a seat on the board, by the name of the person or the slate.
_A_SEAT = re.compile(
    r"^\W*(?:proposal \d*\W*)?(?:to |the |proposal to )?(?:re-?)?(?:elect|appoint)(?:ion of)?\b"
    r"|\bproposals? to (?:re-?)?elect\b|\belection (?:of|as|at|to)\b|\bslate\b.{0,20}\bsubmitted\b|\bnominees?\b|\bnominated\b"
    r"|\b(?:elect|appoint)\w* .{0,60}\bas (?:an? )?(?:\w+ ){0,4}(?:director|trustee|member|commissioner)"
    r"|\bappointed as (?:an? )?director|\bremov(?:e|ed|al)\b.{0,300}\b(?:directors?|board|chair\w*)\b"
    r"|\brecall\b.{0,80}\bdirector", re.IGNORECASE | re.DOTALL)
# The same words in a request about HOW directors are elected or removed.
_ABOUT_SEATS = re.compile(
    r"\bcumulative\b|\bannually\b|\bannual election|\bmajority\b|\bplurality\b|\bvoting standard"
    r"|\breimburse\w*|\badopt an? (?:rule|bylaw|by-law|guideline)\b|\brequest\w*|\brequire\b|\brequirement|\bpolicy\b|\bdeclassif|\breport\b|\bdisclos|\btreatment\b"
    r"|\bwith(?:out| or without) cause\b|\bcandidate (?:lists?|considerations?)\b|\bfair\b"
    r"|\bproposals? (?:regarding|on|for|entitled|relat\w+)\b|\badvisory (?:vote|basis)\b|\bauditors?\b"
    r"|\baccount(?:ants?|ing)\b|\bdiversity\b|\bpolitical\b", re.IGNORECASE)


def is_seat(title: str | None) -> bool:
    """Whether a ballot line elects or removes a member of the board. In a proxy fight filers call
    these lines shareholder proposals; they are votes on persons, not on a request."""
    return bool(_A_SEAT.search(title or "") and not _ABOUT_SEATS.search(title or ""))


def _company(cusip: str | None, name: str | None) -> tuple[str, str]:
    """The company of a line by its code, and by the start of its name (some lines have no code)."""
    return (cusip or "").strip().upper()[:6], "~" + re.sub(r"[^a-z0-9]", "", (name or "").lower())[:18]


def _contested(sponsored: list[tuple], items: list[tuple]) -> set[tuple[str, str]]:
    """Meetings (company, day) at which rivals stood for the board: some filer calls a nominee
    opposed by the company, or two managers file a seat at a US company as a shareholder's item. All
    nominees of such a meeting are left out: Trian's candidates at Walt Disney (2024-04-03) stood as
    management's, and one nominee is on every proxy card. `sponsored`: (institution, CUSIP, name, day,
    title) of shareholder items; `items`: (CUSIP, name, day, title) of nominees."""
    out: set[tuple[str, str]] = set()
    who: dict[tuple, set] = defaultdict(set)
    for c, name, d, title in items:
        if d and _RIVAL.search(_OWN_NOMINEE.sub(" ", title or "")):
            out |= {(k, d) for k in _company(c, name) if k.strip("~")}
    for iid, c, name, d, title in sponsored:
        if d and is_seat(title):
            for k in _company(c, name):
                who[k, d].add(iid)
    return out | {k for k, m in who.items() if len(m) >= 2 and k[0].strip("~")}


def _is_contested(contested: set, cusip: str | None, name: str | None, day: str) -> bool:
    return any((k, day) in contested for k in _company(cusip, name))


LOST_POINT_RUN = 200     # measured 2026-12-30: damaged batches hold 476 lines and more, honest runs at most 82


def _lost_points(led: sqlite3.Connection) -> list[tuple[str, int, int, int]]:
    """(filing, first id, last id, lines with a count) of every batch of lines that lost the decimal point:
    twelve filings of 2024 print 3458.000000 as 3458000000 in batches of about 500 lines, so that 2
    shares outvoted 359. A batch is a long unbroken run of whole millions in a filing in which such
    a count reaches a billion; a split vote in it (45945.9549) is no whole million, but over a billion."""
    whole = "v.shares_voted = 1e6 * CAST(v.shares_voted / 1e6 AS INTEGER)"
    out = []
    for (acc,) in led.execute(f"SELECT DISTINCT v.accession FROM votes v WHERE v.shares_voted >= 1e9 "
                               f"AND {whole} AND {NON_LEGACY_VOTE_SQL}").fetchall():
        run: list[int] = []
        for i, sh in (*led.execute(f"SELECT v.id, v.shares_voted FROM votes v WHERE v.accession=? "
                                  f"AND {NON_LEGACY_VOTE_SQL} ORDER BY v.id", (acc,)), (0, 1)):
            if not sh:
                continue
            if sh % 1e6 == 0 or sh >= 1e9:
                run.append(i)
                continue
            if len(run) >= LOST_POINT_RUN:
                out.append((acc, run[0], run[-1], len(run)))
            run = []
    return sorted(out)


def _shares(line: sqlite3.Row, lost: list) -> float | None:
    """The share count of a line as it was meant."""
    sh = line["shares_voted"]
    if sh and sh >= 1e6 and any(a <= line["id"] <= b and acc == line["accession"] for acc, a, b, _n in lost):
        return sh / 1e6
    return sh


def _slivers(*groupings: dict[tuple, dict]) -> set[int]:
    """Groups (by `id`) in which a manager cast under 5% of the shares it cast at that meeting. A
    proxy fight has two cards that word one item differently: State Street stood FOR and AGAINST one
    lobbying report at Norfolk Southern (2024-05-09), the FOR with 590 of 1.5 million shares. The
    second largest item is the measure, so that one mistyped number hides nothing."""
    top: dict[tuple, list[float]] = defaultdict(lambda: [0.0, 0.0])
    def cast(g): return g["sf"] + g["sa"] + g["sb"] + g["sq"]
    for groups in groupings:
        for k, g in groups.items():
            two = top[k[:4]]
            if (n := cast(g)) > two[1]:
                two[:] = sorted((*two, n), reverse=True)[:2]
    return {id(g) for groups in groupings for k, g in groups.items()
            if k[1] not in CATCH_ALL and 0 < cast(g) < SPLIT_FLOOR * top[k[:4]][1]}


def _grouped(led: sqlite3.Connection, which: str,
             resolvers: dict[str, dict[str, dict]] | None = None, keep_lines: bool = False,
             shared: dict | None = None, left_out: list | None = None, lost: list | None = None) -> dict[tuple, dict]:
    """Collapse fund ballot lines to one decision per (manager, company, meeting,
    item), carrying line and share tallies. `which` is a fixed SQL condition
    chosen by build(), never caller input.

    `resolvers` maps an institution to {cik: key rules} ONLY for multi-group
    institutions. For those the resolved key (by registrant, fund series and
    meeting date) is part of the group key, so lines voted by different advisers
    (under different policies) are never aggregated into one decision. Every
    other institution groups exactly as it always did.

    Lines are read in ledger id order, so group ids are deterministic. Promoted 2022-23
    legacy lines (`legacy_format` set: line-weighted, no share counts) never share a group
    with XML lines: the era is part of the group key. Each group records `weight_basis`.
    Legacy groups also key on the printed item number (`votes.proposal_number`), so two items
    with identical text at one meeting are two decisions; the XML key is unchanged, so XML
    group ids do not move."""
    iso = iso_meeting_date("v.meeting_date")
    groups: dict[tuple, dict] = {}
    legacy: dict[tuple, list] = {}   # the pre-adviser group key -> advisers seen
    for v in led.execute(
        f"""SELECT v.id, f.institution_id AS iid, v.issuer_name, v.cusip, v.isin, {iso} AS md,
                   v.vote_description AS d, v.category_type, v.how_voted, v.shares_voted,
                   v.management_recommendation AS mr, v.accession, f.source_url, f.cik AS fcik,
                   v.vote_series AS vseries, (v.legacy_format IS NOT NULL) AS is_legacy,
                   v.proposal_number AS pnum
            FROM votes v JOIN filings f ON f.accession = v.accession
            WHERE v.is_duplicate = 0 AND {which} AND {NON_LEGACY_VOTE_SQL}
              AND f.institution_id IS NOT NULL
            ORDER BY v.id"""):
        adv = None
        if resolvers and v["iid"] in resolvers:
            adv = resolve_key(resolvers[v["iid"]].get(_norm_cik(v["fcik"])),
                              v["vseries"], v["md"], v["cusip"], v["isin"]) or UNLABELLED
        if shared and foreign_fund(shared, v["iid"], v["fcik"], v["vseries"]):
            left_out.append(v["id"])
            continue
        era = "legacy" if v["is_legacy"] else "xml"
        key = (v["iid"], adv, (v["cusip"] or "").strip().upper() or v["issuer_name"], v["md"],
               norm(v["d"]), era)
        if era == "legacy":     # printed item number: identical-text items stay distinct;
            key += ((v["pnum"] or "").strip(),)    # the XML key (and its ids) is unchanged
        g = groups.get(key)
        if g is None:
            lk = (v["iid"], key[2], key[3], key[4], era, *key[6:])
            seen_adv = legacy.setdefault(lk, [])
            seen_adv.append(adv)
            g = groups[key] = {"row": v, "adviser": adv, "era": era,
                               "extra": len(seen_adv) > 1, "isins": set(), "for": 0, "against": 0, "abstain": 0, "other": 0,
                               "n": 0, "with_m": 0, "against_m": 0, "with_m_sh": 0.0, "against_m_sh": 0.0,
                               "sf": 0.0, "sa": 0.0, "sb": 0.0, "sq": 0.0, "freq": 0,
                               "lines": []}
        # N-PX's "management recommendation" element records whether THIS vote
        # went with (FOR) or against (AGAINST) management — not what management
        # recommended. Say-on-pay shows it plainly: FOR/FOR and AGAINST/AGAINST.
        g["isins"].add(v["isin"])
        cast = _shares(v, lost or [])
        if keep_lines:
            g["lines"].append((v["vseries"], v["how_voted"], cast))
        mr = (v["mr"] or "").strip().upper()
        hv = vote_code(v["how_voted"])
        if mr in ("FOR", "AGAINST") and hv in ("FOR", "AGAINST", "WITHHOLD", "ABSTAIN"):
            side = "with_m" if mr == "FOR" else "against_m"
            g[side] += 1
            g[side + "_sh"] += cast or 0.0
        g["n"] += 1
        sh = cast or 0.0
        if hv in _FREQ_VOTES:
            g["freq"] += 1
            g["sq"] += sh
        if hv == "FOR":
            g["for"] += 1
            g["sf"] += sh
        elif hv in ("AGAINST", "WITHHOLD"):
            g["against"] += 1
            g["sa"] += sh
        elif hv == "ABSTAIN":
            g["abstain"] += 1
            g["sb"] += sh
        else:
            g["other"] += 1

    return groups


def _ids(groups: dict[tuple, dict]) -> list[tuple[int, dict]]:
    """(id, group) pairs. A group that merely splits an older pooled group by
    adviser is numbered after all the others, so every id outside the
    multi-adviser institutions is the one earlier builds gave it: drafts in
    flight cite these ids. Groups of the 2022-23 legacy era come after all XML groups,
    so adding legacy lines never renumbers an XML group."""
    order = []
    for era in ("xml", "legacy"):     # legacy groups are numbered after every XML group
        mine = [g for g in groups.values() if g["era"] == era]
        order += [g for g in mine if not g["extra"]] + [g for g in mine if g["extra"]]
    return list(enumerate(order, 1))


def _hash_id(parts: tuple) -> int:
    """63-bit positive integer from a canonical tuple (fits SQLite's INTEGER PRIMARY KEY)."""
    h = hashlib.sha256("\x1f".join(str(p) for p in parts).encode()).digest()
    return (int.from_bytes(h[:8], "big") & (2 ** 63 - 1)) or 1


def _stable_ids(groups: dict[tuple, dict]) -> list[tuple[int, dict]]:
    """(id, group) pairs with ids derived from WHAT the item is, not from build order, so
    a draft's `proposal_id` survives every later ingest. The identity is the group key
    (institution, company, meeting, normalised wording, era[, legacy item number]). A group
    that merely splits an older pooled group by adviser keeps the pooled group's id for the
    first adviser (as it always did) and adds the adviser to the identity of the others.
    Two groups hashing alike stop the build."""
    out, seen = [], {}
    for key, g in groups.items():
        ident = ("x", *key) if g["extra"] else ("p", key[0], *key[2:])
        pid = _hash_id(ident)
        if pid in seen:
            raise RuntimeError(f"proposal id collision: {ident!r} and {seen[pid]!r} both hash "
                               f"to {pid}; refusing to build")
        seen[pid] = ident
        out.append((pid, g))
    return out


def _multi_group(led: sqlite3.Connection, rules: dict, doc_rules: dict, shared: dict) -> dict[str, set]:
    """The institutions whose votes or policies fall into several adviser groups,
    each with every group key it has (plus UNLABELLED if some line resolves to
    none). Multi-group = vote lines resolve to 2+ distinct keys, OR its policy
    documents carry 2+ distinct keys, OR a document key is none of the
    registrants' keys, OR it has any key at all (registrant or document) and some
    vote lines resolve to none: those lines are a group of their own and must
    never be pooled with, or paired to the policy of, a keyed adviser. Everything
    else builds and answers exactly as before."""
    doc_keys: dict[str, set] = defaultdict(set)
    for (iid, _label), r in doc_rules.items():
        doc_keys[iid] |= rule_keys(r)
    keyed = sorted({iid for iid, m in rules.items() if any(rule_keys(r) for r in m.values())}
                   | set(doc_keys))
    line_keys: dict[str, set] = defaultdict(set)
    unresolved: set[str] = set()
    if keyed:
        iso = iso_meeting_date("v.meeting_date")
        marks = ",".join("?" * len(keyed))
        for v in led.execute(
                f"""SELECT DISTINCT f.institution_id AS iid, f.cik, v.vote_series AS s, {iso} AS md
                    FROM votes v JOIN filings f ON f.accession = v.accession
                    WHERE v.is_duplicate = 0 AND {NON_LEGACY_VOTE_SQL}
                      AND f.institution_id IN ({marks})""", keyed):
            if foreign_fund(shared, v["iid"], v["cik"], v["s"]):
                continue
            k = resolve_key(rules.get(v["iid"], {}).get(_norm_cik(v["cik"])), v["s"], v["md"])
            (line_keys[v["iid"]].add(k) if k else unresolved.add(v["iid"]))
    for iid, m in rules.items():             # the query above does not name companies
        line_keys[iid] |= {r[0] for x in m.values() for r in x.get("issuers") or []}
    out = {}
    for iid in set(keyed) | set(doc_keys):
        reg_keys = set().union(*(rule_keys(r) for r in rules.get(iid, {}).values()))
        if (len(line_keys[iid]) >= 2 or len(doc_keys[iid]) >= 2
                or line_keys[iid] & CATCH_ALL      # nobody's own votes must say so
                or (reg_keys and doc_keys[iid] - reg_keys)
                or (iid in unresolved and (reg_keys or doc_keys[iid]))):
            out[iid] = line_keys[iid] | doc_keys[iid] | ({UNLABELLED} if iid in unresolved else set())
    return out


def _weight_basis(g: dict) -> str:
    """'lines' for the 2022-23 legacy era (no share counts are ever filed there);
    for XML, 'shares' when share counts weighted the position, else 'xml-no-shares'
    (a line that states no count, which must not read as legacy)."""
    if g.get("era") == "legacy":
        return "lines"
    return "shares" if g["sf"] + g["sa"] + g["sb"] > 0 else "xml-no-shares"


def _position(g: dict) -> str:
    if g["sf"] + g["sa"] + g["sb"] > 0:
        return position_from_shares(g["sf"], g["sa"], g["sb"])
    return position_from_shares(g["for"], g["against"], g["abstain"])




def _against_management(g: dict) -> str:
    """WITH, AGAINST or MIXED, weighted exactly as the position is: a sliver of the shares voted
    the other way must not hide a vote against management. '' when no line states it."""
    by_shares = g["with_m_sh"] + g["against_m_sh"] > 0
    side = position_from_shares(*((g["with_m_sh"], g["against_m_sh"]) if by_shares
                                  else (g["with_m"], g["against_m"])), 0)
    return {"FOR": "WITH", "AGAINST": "AGAINST", "SPLIT": "MIXED"}.get(side, "")


def build(ledger_path: Path = DB_PATH, engine_path: Path = ENGINE_PATH,
          institutions: dict | None = None) -> dict:
    """Rebuild the derived index from the ledger. Reads the ledger read-only.
    `institutions` is the registry (config/institutions.yaml) that says which
    adviser votes each registrant and whose policy each document is."""
    if institutions is None:
        from . import registry
        try:
            institutions = registry.load()
        except (OSError, KeyError, AttributeError):
            institutions = {}
    rules = {iid: {_norm_cik(e["cik"]): normalize_rules(e)
                   for e in (inst.get("npx_ciks") or []) if e.get("cik")}
             for iid, inst in institutions.items()}
    doc_rules = {(iid, c["label"]): normalize_rules(c) for iid, inst in institutions.items()
                 for c in (inst.get("commitments") or []) if c.get("label")}
    # Optional per-label `body: {start, end}` regexes bounding the policy text of an
    # HTML page whose navigation would otherwise mint phantom versions.
    body_specs = {}
    for iid, inst in institutions.items():
        for c in inst.get("commitments") or []:
            b = c.get("body")
            if c.get("label") and b:
                if not (isinstance(b, dict) and b.get("start") and b.get("end")):
                    raise ValueError(f"{iid} document {c['label']}: body needs start and end")
                re.compile(b["start"]), re.compile(b["end"])      # bad regex stops the build
                body_specs[(iid, c["label"])] = {"start": b["start"], "end": b["end"]}
    # Optional per-label `markets` (ISO country codes) + `markets_evidence` (the document's own
    # words stating that scope). Unset = scope unknown = unscoped. A scope without its quote,
    # or with a code that is no country, stops the build: a wrong scope drops real votes.
    doc_markets = {}
    for iid, inst in institutions.items():
        for c in inst.get("commitments") or []:
            if "markets" not in c and "markets_evidence" not in c:
                continue
            mk, ev = c.get("markets"), (c.get("markets_evidence") or "").strip()
            if (not isinstance(mk, list) or not mk or not ev
                    or any(m not in ISO_3166_ALPHA2 for m in mk)):
                raise ValueError(f"{iid} document {c.get('label')}: markets needs a list of "
                                 "ISO country codes and a non-empty markets_evidence")
            doc_markets[(iid, c["label"])] = (sorted(set(mk)), ev)
    for iid, m in rules.items():
        for cik, r in m.items():
            validate_rules(r, f"{iid} CIK {cik}")
    for (iid, label), r in doc_rules.items():
        validate_rules(r, f"{iid} document {label}")
    led = _ro(ledger_path)
    # Every archived policy file the ledger names must be where it says. Paths
    # are stored relative (data/commitments/...), so a build run outside the
    # repository root would otherwise read no policy text and still "succeed".
    # Checked first, so a bad run fails in seconds and the old engine is kept.
    # An empty content_path (ledger restored from a bundle) is legitimate.
    paths = [r[0] for r in led.execute(
        "SELECT content_path FROM commitments WHERE superseded=0 AND content_path != ''")]
    missing = [p for p in paths if not Path(p).is_file()]
    if missing:
        led.close()
        raise EngineBuildError(
            f"{len(missing)} of {len(paths)} archived policy files are missing "
            f"(first: {missing[0]}; current directory: {Path.cwd()}). Run from the "
            "repository root, or restore data/commitments/; the previous engine is kept.")
    tmp = engine_path.with_suffix(".building")
    tmp.unlink(missing_ok=True)
    tmp.parent.mkdir(parents=True, exist_ok=True)
    eng = sqlite3.connect(tmp)
    eng.executescript(SCHEMA)
    shared = shared_trusts(institutions)
    split = _multi_group(led, rules, doc_rules, shared)
    left_out: list[int] = []
    lost = _lost_points(led)

    theme_rx = {t: re.compile("|".join(spec["proposal"]), re.IGNORECASE)
                for t, spec in THEMES.items()}
    for iid, inst in institutions.items():
        for e in inst.get("npx_ciks") or []:
            if e.get("cik"):
                r = rules[iid][_norm_cik(e["cik"])]
                eng.execute("INSERT OR REPLACE INTO registrants VALUES (?,?,?,?,?,?,?)",
                            (iid, _norm_cik(e["cik"]), adviser_key(e),
                             e.get("adviser") or adviser_key(e), e.get("adviser_source"),
                             str(e["adviser_verified"]) if e.get("adviser_verified") else None,
                             json.dumps(r) if rule_keys(r) else None))
        for n, note in enumerate(inst.get("voting_scope_notes") or []):
            eng.execute("INSERT INTO scope_notes VALUES (?,?,?)", (iid, n, str(note)))
    for iid, keys in split.items():
        eng.executemany("INSERT INTO adviser_scope VALUES (?,?)", [(iid, k) for k in sorted(keys)])
    resolvers = {iid: rules[iid] for iid in split}
    groups = _grouped(led, f"{proposer_sql()} = 'SECURITY HOLDER'", resolvers, True, shared, left_out, lost)
    # Management's director nominees: where board-composition policy is acted on.
    dgroups = _grouped(led, f"v.category_type = 'DIRECTOR ELECTIONS' AND {proposer_sql()} IN "
                       "('ISSUER', 'UNKNOWN')", resolvers, False, shared, left_out, lost)
    # Management's say-on-pay items (N-PX category SECTION 14A SAY-ON-PAY VOTES), so
    # pay policy can be set beside pay votes. Frequency items are kept, marked.
    pgroups = _grouped(led, f"v.category_type = 'SECTION 14A SAY-ON-PAY VOTES' AND {proposer_sql()} <> 'SECURITY HOLDER'",
                       resolvers, False, shared, left_out, lost)
    # Where a filer gives no ISIN, the company's other lines say in which country it issued its shares.
    # Four in five must be American: half of Petrobras' lines are about its shares in New York, and its board is no US
    # matter for that. (Measured 2026-12-30: at every meeting that
    # this decides, the company is foreign; two US companies stand below it, First Bancorp and Ferguson, without a proxy fight.)
    countries: dict[str, Counter] = defaultdict(Counter)
    for g in (*dgroups.values(), *groups.values(), *pgroups.values()):
        if country := isin_country(g["isins"]):
            for k in _company(g["row"]["cusip"], g["row"]["issuer_name"]):
                countries[k][country] += 1

    def american(cusip, name):
        code, by_name = _company(cusip, name)
        c = countries[by_name] or countries[code]
        return c["US"] > 0.8 * c.total()

    slivers = _slivers(groups, dgroups, pgroups)

    rows, fts, bk_items, line_rows, seats, labels = [], [], [], [], [], []
    n_seats = 0
    for pid, g in _stable_ids(groups):
        v = g["row"]
        desc = v["d"] or ""
        country = isin_country(g["isins"])
        labels.append((v["accession"], country, desc))
        us = american(v["cusip"], v["issuer_name"])
        if (country == "US" or country is None and us) and is_seat(desc):
            n_seats += 1
            if us:
                seats.append((v["iid"], v["cusip"], v["issuer_name"], v["md"] or "", desc))
            continue
        if id(g) in slivers:
            continue
        themes = [t for t, rx in theme_rx.items() if rx.search(desc)]
        md = v["md"] or ""
        year = int(md[:4]) if md[:4].isdigit() else None
        bkey = _ballot_key(v["cusip"], v["issuer_name"], md, desc)
        bk_items.append({"key": bkey, "date": md, "tokens": _ballot_tokens(desc),
                         "rollback": is_rollback(desc), "owners": {(v["iid"], g["adviser"])},
                         "who": (v["cusip"] or "").strip().upper()
                         or re.sub(r"[^a-z0-9]", "", (v["issuer_name"] or "").lower())[:24]})
        rows.append((pid, v["iid"], v["issuer_name"], (v["cusip"] or "").strip().upper(), md,
                     year, desc, v["category_type"],
                     _against_management(g),
                     _position(g),
                     g["n"], g["for"],
                     g["against"], g["abstain"] + g["other"],
                     "," + ",".join(themes) + "," if themes else "",
                     int(is_rollback(desc)),
                     bkey,
                     v["accession"], v["source_url"] or "", v["id"], g["adviser"],
                     _weight_basis(g), country))
        fts.append((pid, desc, v["issuer_name"] or ""))
        line_rows += [(pid, *ln) for ln in g["lines"]]
        g["lines"] = []
    canon = _merge_ballot_keys(bk_items)
    unclear = unclear_directions([
        ballot_to_judge(r[0], (r[1], r[20]), r[9], r[14], r[6], r[3], r[2], r[4], canon[r[16]])
        for r in rows if r[14]])
    rows = [(*r[:15], int(r[15] or r[0] in unclear), canon[r[16]], *r[17:]) for r in rows]
    eng.executemany("INSERT INTO proposals VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    eng.executemany("INSERT INTO proposal_lines VALUES (?,?,?,?)", line_rows)
    del line_rows
    eng.executemany("INSERT INTO proposal_fts(rowid, description, issuer_name) VALUES (?,?,?)", fts)

    contested = _contested(seats, [(g["row"]["cusip"], g["row"]["issuer_name"], g["row"]["md"], g["row"]["d"])
                                   for g in dgroups.values()])
    drows, n_contested = [], 0
    for did, g in _ids(dgroups):
        v = g["row"]
        md = v["md"] or ""
        cusip = (v["cusip"] or "").strip().upper()
        if _is_contested(contested, cusip, v["issuer_name"], md):
            n_contested += 1
            continue
        if id(g) in slivers:
            continue
        drows.append((did, v["iid"], v["issuer_name"], cusip, md,
                      int(md[:4]) if md[:4].isdigit() else None, v["d"] or "", _position(g),
                      g["n"], g["for"], g["against"], g["abstain"] + g["other"],
                      f"{cusip}|{md}" if cusip and md else "",
                      v["accession"], v["source_url"] or "", v["id"],
                      isin_country(g["isins"]), g["adviser"], _weight_basis(g)))
    eng.executemany("INSERT INTO director_votes VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", drows)

    prows = []
    for pid_, g in _ids(pgroups):
        if id(g) in slivers:
            continue
        v = g["row"]
        md = v["md"] or ""
        cusip = (v["cusip"] or "").strip().upper()
        desc = v["d"] or ""
        prows.append((pid_, v["iid"], v["issuer_name"], cusip, md,
                      int(md[:4]) if md[:4].isdigit() else None, desc,
                      "frequency" if g["freq"] or _FREQ_DESC.search(desc) else
                      "merger" if _MERGER_PAY.search(desc) else "approval",
                      _position(g), g["n"], g["for"], g["against"], g["abstain"] + g["other"],
                      f"{cusip}|{md}" if cusip and md else "",
                      v["accession"], v["source_url"] or "", v["id"],
                      isin_country(g["isins"]), g["adviser"], _weight_basis(g)))
    eng.executemany("INSERT INTO pay_votes VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", prows)
    del pgroups

    # Policy text: one row per change of TEXT (the earliest capture of each stretch: the
    # date that wording is first demonstrably public). A wording that returns is a version.
    latest: dict[tuple, str] = {}
    n_versions = 0
    sid = 0
    for c in led.execute(
        """SELECT id, institution_id, doc_label, url, sha256, identity_sha256, content_path,
                  wayback_timestamp, retrieval_date, doc_created_at, public_by, via
           FROM commitments WHERE superseded=0
           ORDER BY COALESCE(NULLIF(substr(wayback_timestamp,1,8),''),
                             NULLIF(replace(public_by,'-',''),''),
                             replace(retrieval_date,'-','')), id"""):
        # '' = no local file (a ledger restored from a release bundle): Path('')
        # is the current directory, which exists, so test for the string first.
        path = Path(c["content_path"]) if c["content_path"] else None
        text = extract_text(path) if path is not None and path.is_file() else ""
        spec = body_specs.get((c["institution_id"], c["doc_label"]))
        if spec:
            # Bounded to the policy body. A capture whose markers do not match
            # is unreadable: no sentences, logged.
            body = bound_body(text, spec) if text else None
            if body is None and text:
                logger.warning("%s/%s capture %s: body markers not found; treated as "
                               "unreadable", c["institution_id"], c["doc_label"], c["id"])
            text = body or ""
        # Identity: the persisted hash first; else computed from the bounded text; else
        # unreadable. Never the raw bytes. Shared with release/site/dataset/newsroom.
        ih = c["identity_sha256"] or identity_hash(text)
        if not ih:
            logger.warning("%s/%s capture %s: no identity hash and no readable text; "
                           "treated as unreadable", c["institution_id"], c["doc_label"], c["id"])
        doc, ident = (c["institution_id"], c["doc_label"]), ih or "unreadable:" + c["sha256"]
        if latest.get(doc) == ident:
            continue
        latest[doc] = ident
        n_versions += 1
        sents, short = split_text(text)
        eng.executemany("INSERT INTO policy_fragments VALUES (?,?,?)",
                        [(c["id"], n, t) for n, t in short.items()])
        wb = c["wayback_timestamp"] or ""
        captured = (f"{wb[:4]}-{wb[4:6]}-{wb[6:8]}" if wb
                    else (c["public_by"] or c["retrieval_date"][:10]))
        # The version's key is resolved from the document's history on the day
        # the text was demonstrably public (`captured`), the same date the
        # in-force rule uses. The authored date is NOT used: a policy is
        # routinely written days before it takes effect (VPM's authored
        # 2026-01-06, effective 2026-01-12), which would key it to the old group.
        drules = doc_rules.get((c["institution_id"], c["doc_label"]))
        mk = doc_markets.get((c["institution_id"], c["doc_label"]))
        eng.execute("INSERT INTO policy_versions VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (c["id"], c["institution_id"], c["doc_label"], c["url"], captured,
                     (c["doc_created_at"] or "")[:10],
                     "wayback" if wb else (c["via"] or "live"),
                     f"https://web.archive.org/web/{wb}/{c['url']}" if wb else "",
                     c["sha256"], len(sents),
                     resolve_key(drules, None, captured), captured,
                     json.dumps(mk[0]) if mk else None, mk[1] if mk else None))
        for seq, s in enumerate(sents):
            sid += 1
            eng.execute("INSERT INTO policy_sentences VALUES (?,?,?,?,?,?)",
                        (sid, c["id"], c["institution_id"], seq, s, norm(s)))
            eng.execute("INSERT INTO policy_fts(rowid, text) VALUES (?,?)", (sid, s))

    restored = led.execute("SELECT source FROM ingest_runs WHERE source LIKE 'restore:%' "
                           "ORDER BY id DESC LIMIT 1").fetchone()
    stats = {
        "built_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "ballot_lines": sum(g["n"] for g in groups.values()),
        "proposals": len(rows),
        "director_items": len(drows),
        "pay_items": len(prows),
        "multi_adviser_institutions": ",".join(sorted(split)),
        "shared_trust_lines_left_out": len(left_out),
        "shifted_filings": ",".join(_shifted_filings(
            [(r[17], r[1], _issuer_code(r[3]), r[4]) for r in rows])),
        "contested_meetings": sum(not k.startswith("~") for k, _day in contested),
        "contested_items_left_out": n_contested,
        "seats_left_out": n_seats,
        "slivers_left_out": len(slivers),
        "lost_point_lines": sum(b[3] for b in lost),
        "lost_point_batches": json.dumps(lost),
        "mislabelled_filings": ",".join(_mislabelled_filings(labels)),
        "policy_versions": n_versions,
        "policy_sentences": sid,
        "ledger_max_vote_id": led.execute("SELECT MAX(id) FROM votes").fetchone()[0],
        "source_state": source_state(led),
        "rules": rules_sha(),
        **({"restored_from": restored["source"][len("restore:"):]} if restored else {}),
    }
    eng.executemany("INSERT INTO meta VALUES (?,?)", [(k, str(v)) for k, v in stats.items()])
    eng.commit()
    eng.close()
    led.close()
    tmp.replace(engine_path)
    return stats


def source_state(led: sqlite3.Connection) -> str:
    """Fingerprint of everything the index is made of: the votes, filings and policy versions
    of the ledger, the register of managers and this code. An edit in place (a corrected
    unit, a new duplicate flag, a better rule) leaves the highest vote id as it was, so the
    id alone calls an outdated index current."""
    h = hashlib.sha256()
    for sql in (
            "SELECT how_voted, is_duplicate, legacy_format, COUNT(*), SUM(id), "
            "SUM(CAST(COALESCE(shares_voted, 0) AS INTEGER)) FROM votes GROUP BY 1, 2, 3 ORDER BY 1, 2, 3",
            "SELECT accession, institution_id, period_of_report, report_type FROM filings ORDER BY 1",
            "SELECT id, institution_id, doc_label, text_sha256, wayback_timestamp, public_by, retrieval_date, "
            "doc_created_at FROM commitments WHERE superseded = 0 ORDER BY 1"):
        for row in led.execute(sql):
            h.update(repr(tuple(row)).encode())
    h.update(rules_sha().encode())
    return h.hexdigest()


def rules_sha() -> str:
    """Fingerprint of what decides how a vote is counted: this code and the register of managers."""
    from .registry import CONFIG_PATH
    here, h = Path(__file__).parent, hashlib.sha256()
    for f in (CONFIG_PATH, here / "engine.py", here / "contradictions.py"):
        h.update(Path(f).read_bytes())
    # ... and what `ledger` says about a line's day and about filings that cannot be used
    h.update(repr((iso_meeting_date("d"), NON_LEGACY_VOTE_SQL, proposer_sql())).encode())
    h.update(inspect.getsource(vote_code).encode())
    return h.hexdigest()


# --------------------------------------------------------------------- tools

class Engine:
    """Read-only query surface. One instance per process; cheap to create."""

    def __init__(self, engine_path: Path = ENGINE_PATH, ledger_path: Path = DB_PATH):
        if not Path(engine_path).exists():
            raise FileNotFoundError(
                f"{engine_path} not built — run `glasshouse engine build` first")
        self.db = _ro(Path(engine_path))
        self.ledger = _ro(Path(ledger_path))
        self._companies: list[tuple[str, str]] = []
        self._names = {r["id"]: r["display_name"] for r in
                       self.ledger.execute("SELECT id, display_name FROM institutions")}

    # -- helpers
    def _inst(self, q: str | None) -> str | None:
        if not q:
            return None
        ql = q.strip().lower()
        if ql in self._names:
            return ql
        hits = [i for i, n in self._names.items() if ql in n.lower() or ql in i]
        if len(hits) != 1:
            raise ValueError(f"institution {q!r} matches {hits or 'nothing'}; "
                             f"known ids: {', '.join(sorted(self._names))}")
        return hits[0]

    def _company_sql(self, alias: str, wanted: str, also: list = ()) -> tuple[str, list]:
        """The rows of the one company `wanted` names; ValueError when it fits several. `also`:
        more companies to look among than those voted on."""
        if not self._companies:
            self._companies = [
                (r[0] or "", _issuer_code(r[1]), r[2]) for t in
                ("proposals", "director_votes", "pay_votes") if self._has(t) for r in
                self.db.execute(f"SELECT issuer_name, cusip, COUNT(*) FROM {t} GROUP BY 1, 2")]
        names, codes = _find_company(wanted, [*self._companies, *also])
        marks = ",".join("?" * len(codes))
        return (f"({alias}.issuer_name IN ({','.join('?' * len(names))}) OR {alias}.cusip IN "
                f"({marks}) OR (LENGTH({alias}.cusip) = 9 AND substr({alias}.cusip, 1, 6) IN "
                f"({marks})))", [*sorted(names), *sorted(codes), *sorted(codes)])

    def _has(self, table: str) -> bool:
        return bool(self.db.execute("SELECT 1 FROM sqlite_master WHERE name=?",
                                    (table,)).fetchone())

    def advisers_of(self, institution: str) -> dict:
        """The adviser groups of an institution: the distinct known keys (votes
        and policy documents), whether some votes have none on record, and
        whether the answer is `multi` (two or more groups = separately voted
        funds or documents that do not govern all the votes)."""
        iid = self._inst(institution)
        if self._has("adviser_scope"):
            keys = {r[0] for r in self.db.execute(
                "SELECT adviser FROM adviser_scope WHERE institution_id=?", (iid,))}
            if keys:
                return {"institution": iid, "known": sorted(keys - {UNLABELLED}),
                        "unlabelled": int(UNLABELLED in keys), "multi": True}
            rows = self.db.execute("SELECT adviser FROM registrants WHERE institution_id=?",
                                   (iid,)).fetchall()
            known = sorted({r["adviser"] for r in rows if r["adviser"]})
            return {"institution": iid, "known": known,
                    "unlabelled": sum(1 for r in rows if not r["adviser"]), "multi": False}
        rows = self.db.execute("SELECT adviser FROM registrants WHERE institution_id=?",
                               (iid,)).fetchall()      # an engine built before series rules
        known = sorted({r["adviser"] for r in rows if r["adviser"]})
        return {"institution": iid, "known": known,
                "unlabelled": sum(1 for r in rows if not r["adviser"]),
                "multi": len(known) >= 2}

    def _notes(self, institution) -> list[str]:
        """The institution's `voting_scope_notes`, verbatim."""
        if not institution or not self._has("scope_notes"):
            return []
        iid = self._inst(institution)
        return [r[0] for r in self.db.execute(
            "SELECT note FROM scope_notes WHERE institution_id=? ORDER BY seq", (iid,))]

    def _need_policy(self, iid: str, sc) -> None:
        """Pairing policy text with one adviser's votes needs a document THAT
        adviser published: never another group's text as a stand-in."""
        if not sc or not self.advisers_of(iid)["multi"]:
            return
        if sc == EXTERNAL:
            raise ValueError(f"{iid}: adviser {EXTERNAL} (externally advised series) is never "
                             "paired with a policy document: no archived document governs "
                             "those votes")
        if sc == UNDATED:
            raise ValueError(f"{iid}: {UNDATED} votes (meeting date unreadable, so the adviser "
                             "in force cannot be told) are never paired with a policy document")
        if not self.db.execute("SELECT 1 FROM policy_versions WHERE institution_id=? "
                               "AND adviser=?", (iid, sc)).fetchone():
            raise ValueError(f"{iid}: no archived policy for the adviser that cast these votes "
                             f"({sc}); another adviser's document is not a substitute")

    def _scope(self, institution, adviser) -> str | None:
        """Validate `adviser=` for an institution. Returns the key to filter on, or
        None when no filter applies (none given, or the institution has only one
        adviser so there is nothing to separate). Strict: an adviser the
        institution does not have is refused, never ignored."""
        if adviser in (None, ""):
            return None
        if not institution:
            raise ValueError("`adviser` needs `institution`: advisers belong to one institution")
        info = self.advisers_of(institution)
        if info["multi"]:
            valid = info["known"] + ([UNLABELLED] if info["unlabelled"] else [])
            if adviser not in valid:
                raise ValueError(f"{info['institution']} has no adviser {adviser!r}; "
                                 f"valid: {', '.join(valid)}")
            return adviser
        if adviser in info["known"]:
            return None
        raise ValueError(f"{info['institution']} has no adviser {adviser!r} on record; "
                         f"valid: {', '.join(info['known']) or 'none (no registrant carries one)'}")

    def _need_adviser(self, institution: str, adviser, what: str) -> str | None:
        """For tools that pair policy text with votes: a multi-adviser institution
        is refused without `adviser`, because the pairing would be false."""
        info = self.advisers_of(institution)
        if info["multi"] and not adviser:
            raise ValueError(
                f"{what} pairs policy text with votes, but {info['institution']}'s funds are "
                f"voted by different advisers under different policies "
                f"({', '.join(info['known'])}): pass adviser= (one of them)")
        return self._scope(institution, adviser)

    def _only_group(self, table: dict, institution, adviser) -> dict:
        """Restrict a peers-type table (keyed `institution` or `institution/ADVISER`) to
        one group's row(s). `adviser` needs `institution` and is validated like
        everywhere else; the ranking and the shared set were already computed over
        ALL managers, so scoping changes what is shown, never the figures."""
        iid = self._inst(institution)
        sc = self._scope(iid, adviser)
        if not iid:
            return table
        if sc:
            keep = {f"{iid}/{sc}"}
        elif adviser:                      # the group's only adviser: its row is the group
            keep = {iid}
        else:
            keep = {k for k in table if k == iid or k.startswith(f"{iid}/")}
        return {k: v for k, v in table.items() if k in keep}

    def _pooled(self, institution, adviser) -> list[str]:
        """Caveats for a vote answer about an institution: its own scope notes,
        and the pooled-advisers warning for an unscoped multi-group answer."""
        if not institution:
            return []
        out = self._notes(institution)
        info = self.advisers_of(institution)
        if not info["multi"]:
            return out
        if EXTERNAL in info["known"] and adviser in (None, "", EXTERNAL):
            out.append(f"{EXTERNAL} votes belong to series advised by an outside manager: "
                       "no archived policy document governs them, so they are never paired "
                       "with one.")
        if UNDATED in info["known"] and adviser in (None, "", UNDATED):
            out.append(f"{UNDATED} votes are lines whose meeting date cannot be read on a "
                       "registrant or series whose adviser changes by date: the adviser in "
                       "force is unknown, so they are never paired with a policy document.")
        if adviser:
            return out
        return [*out, f"POOLED ADVISERS: {info['institution']}'s funds are voted by different "
                f"advisers ({', '.join(info['known'])}) under different voting policies. These "
                "figures pool separately-voted funds (each adviser's decision is its own item). "
                "Pass adviser= to scope them, and never set them against one adviser's policy."]

    def _where(self, *, institution=None, theme=None, query=None, company=None, year=None,
               position=None, include_rollback=False, since=None, until=None, adviser=None):
        w, p, join = ["1=1"], [], ""
        if institution:
            w.append("p.institution_id = ?")
            p.append(self._inst(institution))
        sc = self._scope(institution, adviser)
        if sc:
            w.append("p.adviser = ?")
            p.append(sc)
        if theme:
            if theme not in THEMES:
                raise ValueError(f"unknown theme {theme!r}; known: {', '.join(THEMES)}. "
                                 "Use query= for free text.")
            w.append("p.themes LIKE ?")
            p.append(f"%,{theme},%")
            if not include_rollback:
                w.append("p.oppositional = 0")
        if query:
            join = "JOIN proposal_fts ON proposal_fts.rowid = p.proposal_id"
            w.append("proposal_fts MATCH ?")
            p.append(query)
        if company:
            sql, args = self._company_sql("p", company)
            w.append(sql)
            p += args
        if year:
            w.append("p.year = ?")
            p.append(int(year))
        if _iso(since, "since"):
            w.append("p.meeting_date >= ?")
            p.append(since)
        if _iso(until, "until"):         # text order: an unreadable "00/22/2024" is no early date
            w.append("p.meeting_date <= ? AND p.meeting_date GLOB '[12][0-9][0-9][0-9]-*'")
            p.append(until)
        if position:
            w.append("p.position = ?")
            p.append(position.upper())
        return join, " AND ".join(w), p

    @staticmethod
    def _prop(r) -> dict:
        return {"proposal_id": r["proposal_id"], "institution": r["institution_id"],
                "adviser": r["adviser"],
                "company": r["issuer_name"], "cusip": r["cusip"],
                "meeting_date": r["meeting_date"], "proposal": r["description"],
                "category": r["category"], "voted_vs_management": r["mgmt_rec"],
                "position": r["position"], "weight_basis": r["weight_basis"],
                "fund_lines": {"total": r["n_lines"], "for": r["n_for"],
                               "against": r["n_against"], "other": r["n_other"]},
                "themes": [t for t in r["themes"].split(",") if t],
                "asks_to_roll_back_theme": bool(r["oppositional"]) and is_rollback(r["description"]),
                "direction_unclear": bool(r["oppositional"]) and not is_rollback(r["description"]),
                "accession": r["accession"], "source_url": r["source_url"]}

    @staticmethod
    def _tally(rows, split_basis: bool = False) -> dict:
        if split_basis:
            out = Engine._tally(rows)
            by_basis = defaultdict(list)
            for r in rows:
                by_basis[r["weight_basis"]].append(r)
            # pooled keys unchanged; line- and share-weighted decisions also tallied apart
            out["by_weight_basis"] = {b: Engine._tally(rs) for b, rs in sorted(
                by_basis.items(), key=lambda kv: kv[0] or "")}
            return out
        t = defaultdict(int)
        for r in rows:
            t[r["position"]] += r["n"]
        decided = t["FOR"] + t["AGAINST"]
        return {"proposals": sum(t.values()), "for": t["FOR"], "against": t["AGAINST"],
                "split": t["SPLIT"], "abstain": t["ABSTAIN"], "none": t["NONE"],
                "mixed": t["MIXED"],
                "support_rate": round(t["FOR"] / decided, 4) if decided else None}

    def _basis(self, table: str, alias: str, join: str, w: str, p: list) -> list[str]:
        """A caveat when the rows an answer draws on mix weight bases: 2022-23 legacy
        decisions are line-weighted (no share counts filed), July 2023+ are share-weighted.
        A rate or year-to-year change across both compares unlike things. A `company` filter
        adds the names it matched. Empty otherwise."""
        note = self._matched(table, alias, join, w, p)
        by_year: dict = defaultdict(dict)
        for r in self.db.execute(
                f"SELECT {alias}.year y, {alias}.weight_basis b, COUNT(*) n FROM {table} {alias} "
                f"{join} WHERE {w} GROUP BY y, b", p):
            by_year[r["y"]][r["b"]] = r["n"]
        bases = {b for bs in by_year.values() for b in bs}
        if "lines" not in bases or len(bases) < 2:   # only the legacy era mixes bases
            return note
        detail = "; ".join(f"{y}: " + ", ".join(f"{n} {b}-weighted" for b, n in sorted(bs.items()))
                           for y, bs in sorted(by_year.items(), key=lambda kv: kv[0] or 0))
        return [*note, f"{MIXED_BASIS}: these results mix line-weighted decisions (2022-23 legacy "
                "filings print no share counts: the position counts each fund line once) with "
                f"share-weighted decisions (July 2023 onward) [{detail}]. Rates, positions and "
                "year-to-year changes are NOT comparable across the two bases: a fund holding "
                "one share counts like one holding a million. Compare within one basis, or "
                "narrow with since=/until=."]

    def _matched(self, table: str, alias: str, join: str, w: str, p: list) -> list[str]:
        """Which issuers a `company` filter matched: a name can fit several companies."""
        if ".issuer_name IN (" not in w:
            return []
        names = [r[0] for r in self.db.execute(
            f"SELECT DISTINCT UPPER({alias}.issuer_name) FROM {table} {alias} {join} "
            f"WHERE {w} ORDER BY 1", p)]
        return [f"The company filter matched {len(names)} issuer name(s): "
                f"{'; '.join(names[:12])}{' ...' if len(names) > 12 else ''}. Check that they "
                "are the company you mean."]

    def _weighting(self, table: str, alias: str, join: str, w: str, p: list) -> list[str]:
        """What weights the positions in THESE rows, stated from the rows themselves:
        share-weighted only for `shares` decisions, line-weighted for `lines` (2022-23
        legacy) and `xml-no-shares` ones; both, never pooled, when mixed."""
        bases = {r["b"] for r in self.db.execute(
            f"SELECT DISTINCT {alias}.weight_basis b FROM {table} {alias} {join} WHERE {w}", p)}
        out = []
        if "shares" in bases:
            out.append("Share-weighted decisions: SPLIT means the minority side carried at "
                       "least 5% of the shares voted.")
        if bases - {"shares"}:
            out.append("Line-weighted decisions (2022-23 legacy filings, or XML lines that "
                       "filed no share counts): no share counts exist, each fund line counts "
                       "once, and SPLIT means the minority side carried at least 5% of the "
                       "lines.")
        if len(out) == 2:
            out.append("Both weightings are present in this result: positions are not "
                       "comparable across them (each decision carries its `weight_basis`).")
        return out

    # -- 1. orientation
    def coverage(self) -> dict:
        """What the record contains and where it stops. Read this first."""
        meta = {r["key"]: r["value"] for r in self.db.execute("SELECT * FROM meta")}
        per = []
        for iid, name in sorted(self._names.items()):
            v = self.db.execute(
                "SELECT COUNT(*) n, MIN(meeting_date) lo, MAX(meeting_date) hi "
                "FROM proposals WHERE institution_id=?", (iid,)).fetchone()
            pv = self.db.execute(
                "SELECT COUNT(*) n, MIN(captured) lo, MAX(captured) hi "
                "FROM policy_versions WHERE institution_id=?", (iid,)).fetchone()
            reg = self.ledger.execute(
                "SELECT COUNT(DISTINCT cik) FROM filings WHERE institution_id=? "
                "AND form_type LIKE 'N-PX%'", (iid,)).fetchone()[0]
            if v["n"] or pv["n"]:
                yrs = {r["year"]: r["n"] for r in self.db.execute(
                    "SELECT year, COUNT(*) n FROM proposals WHERE institution_id=? "
                    "GROUP BY year ORDER BY year", (iid,))}
                seasons: dict = defaultdict(int)
                for r in self.ledger.execute(
                        "SELECT period_of_report p FROM filings WHERE institution_id=? "
                        "AND form_type LIKE 'N-PX%' AND report_type LIKE '%VOTING REPORT%'",
                        (iid,)):
                    pr = (r["p"] or "").strip()
                    y = pr[:4] if pr[:4].isdigit() else pr[-4:]
                    seasons[int(y) if y.isdigit() else "unknown"] += 1
                dyrs = {r["year"]: r["n"] for r in self.db.execute(
                    "SELECT year, COUNT(*) n FROM director_votes WHERE institution_id=? "
                    "GROUP BY year ORDER BY year", (iid,))}
                pyrs = {r["year"]: r["n"] for r in self.db.execute(
                    "SELECT year, COUNT(*) n FROM pay_votes WHERE institution_id=? "
                    "AND kind='approval' GROUP BY year ORDER BY year", (iid,))}
                adv = {}
                if self.advisers_of(iid)["multi"]:
                    for r in self.db.execute(
                            "SELECT adviser, COUNT(*) n FROM proposals WHERE institution_id=? "
                            "GROUP BY adviser", (iid,)):
                        adv[r["adviser"]] = {"shareholder_proposals": r["n"]}
                    for r in self.db.execute(
                            "SELECT adviser, COUNT(*) n FROM director_votes WHERE "
                            "institution_id=? GROUP BY adviser", (iid,)):
                        adv.setdefault(r["adviser"], {})["director_items"] = r["n"]
                    for r in self.db.execute(
                            "SELECT adviser, COUNT(*) n FROM pay_votes WHERE "
                            "institution_id=? AND kind='approval' GROUP BY adviser", (iid,)):
                        adv.setdefault(r["adviser"], {})["pay_items"] = r["n"]
                per.append({"institution": iid, "name": name,
                            **({"by_adviser": adv, "advisers": sorted(adv)} if adv else {}),
                            "fund_registrants_on_file": reg,
                            "vote_filings_by_season": dict(sorted(
                                seasons.items(), key=lambda kv: str(kv[0]))),
                            "director_items_by_year": dyrs,
                            "pay_items_by_year": pyrs,
                            "proposals_by_year": yrs,
                            "shareholder_proposals": v["n"],
                            "votes_from": v["lo"], "votes_to": v["hi"],
                            "policy_versions": pv["n"],
                            "policy_from": pv["lo"], "policy_to": pv["hi"]})
        by_year = {r["year"]: r["n"] for r in self.db.execute(
            "SELECT year, COUNT(*) n FROM proposals GROUP BY year ORDER BY year")}
        return _env("coverage", {}, {"index": meta, "institutions": per,
                                     "proposals_by_year": by_year,
                                     "themes": sorted(THEMES)},
                    ["Votes are SEC N-PX filings: US-registered funds only. A manager's "
                     "separate accounts and non-US funds are not here.",
                     "proposals() and its tools cover shareholder-sponsored items only. "
                     "Management's director nominees have their own tools "
                     "(director_record, director_votes, director_peers). Say-on-pay "
                     "items are indexed too (pay_record). Other management proposals "
                     "(auditors, etc.) are in the ledger but not indexed.",
                     "`vote_filings_by_season` counts voting reports on file per N-PX "
                     "season (July to June, named by its end year). A season with fewer "
                     "filings than the one before may be only partly ingested: do not "
                     "compare it with a full season.",
                     "A year with few proposals is thin coverage, not a quiet year. Check "
                     "each manager's `proposals_by_year` before comparing two years: a "
                     "sharp fall usually means filings are missing, not that behaviour "
                     "changed.",
                     "`fund_registrants_on_file` is how many of a manager's fund trusts are "
                     "ingested — often a handful of a large complex. Use filers() before "
                     "writing 'X's funds'; say 'the funds on file'.",
                     "An institution with one policy version has no edit history.",
                     "Meetings before 2023-07-01 come from 2022-23 legacy text filings: "
                     "positions there are line-weighted (no share counts filed) and the "
                     "items are not categorised, so director_record and pay_record omit "
                     "that season. Each proposal carries `weight_basis`.",
                     *[f"POOLED ADVISERS: {p['institution']} has separately-voted funds "
                       f"({', '.join(p['advisers'])}); its totals pool them. See `by_adviser` "
                       "and pass adviser= to the vote tools."
                       for p in per if p.get("advisers")]])

    # -- 2. what they said
    def policy_versions(self, institution: str, adviser=None) -> dict:
        """Every archived version of a manager's policy documents, dated."""
        iid = self._inst(institution)
        sc = self._scope(iid, adviser)
        rows = [{**dict(r), "readable": r["n_sentences"] >= READABLE_MIN}
                for r in self.db.execute(
                    "SELECT * FROM policy_versions WHERE institution_id=? "
                    + ("AND adviser=? " if sc else "") + "ORDER BY captured",
                    (iid, sc) if sc else (iid,))]
        return _env("policy_versions", _clean(institution=iid, adviser=adviser), rows,
                    [*self._notes(iid), *self._policy_owner_note(iid, adviser),
                     *self._no_text_notes(),
                     "`readable: false` is a capture whose text could not be extracted. It "
                     "proves nothing about what the policy said and is never treated as "
                     "the policy in force.",
                     "Gaps between captures are gaps in the ARCHIVE. Managers revise "
                     "annually; a missing year is a version we do not hold.",
                     "`captured` is the day the text was archived: it proves the wording "
                     "was public by then, not when it was published.",
                     "`authored` is the creation date written by the manager's own "
                     "software; it corroborates the order of versions, nothing more.",
                     *(["A version's `adviser` key is resolved from the document's "
                        "adviser_key_history on its `captured` date (`adviser_key_date`), "
                        "not its `authored` date: a policy is often written days before it "
                        "takes effect."] if any(r["adviser"] for r in rows) else []),
                     *[g for g in (_authored_gap(r) for r in rows) if g]])

    def policy_counts(self, institution: str, adviser=None) -> dict:
        """How many versions of each policy document the archive holds — one row
        per document, so a draft can cite a count (`[doc_label=…].versions`)."""
        pv = self.policy_versions(institution, adviser)
        by: dict = {}
        for v in pv["result"]:
            r = by.setdefault(v["doc_label"], {
                "doc_label": v["doc_label"], "institution_id": v["institution_id"],
                "adviser": v["adviser"], "versions": 0, "readable_versions": 0,
                "first_captured": v["captured"], "last_captured": v["captured"]})
            r["versions"] += 1
            r["readable_versions"] += bool(v["readable"])
            r["first_captured"] = min(r["first_captured"], v["captured"])
            r["last_captured"] = max(r["last_captured"], v["captured"])
            if r["adviser"] != v["adviser"]:
                r["adviser"] = None          # a document whose owner changed
        return _env("policy_counts", pv["args"], sorted(by.values(), key=lambda r: r["doc_label"]),
                    ["A count of versions HELD in the archive, not of versions the manager "
                     "published: gaps between captures are versions we do not hold.",
                     "`versions` counts every capture with distinct text, including "
                     "unreadable ones; cite `readable_versions` for versions whose wording "
                     "is on file.",
                     "`adviser` is null when the document's versions belong to different "
                     "advisers over time; see policy_versions for each one."])

    def _no_text_notes(self, ids=None) -> list[str]:
        """Say so when archived versions are on record but their wording is not on disk
        (a ledger restored from a release bundle ships URLs and hashes, not text).
        `ids` limits the check to those commitment ids; None = any version."""
        q, p = "SELECT COUNT(*) FROM policy_versions WHERE n_sentences = 0", []
        if ids:
            q += f" AND commitment_id IN ({','.join('?' * len(ids))})"
            p = list(ids)
        if not self.db.execute(q, p).fetchone()[0]:
            return []
        row = self._has("meta") and self.db.execute(
            "SELECT value FROM meta WHERE key='restored_from'").fetchone()
        origin = (f"This ledger was restored from release bundle {row[0].split(':')[0]}, "
                  "which carries policy URLs, hashes and dates but not policy text. "
                  if row else "")
        return [f"{origin}Some archived versions have no policy text on disk, so there is no "
                "wording to search or diff: an empty result here is NOT evidence that a "
                "policy lacks or dropped a provision. Re-fetch the public text with "
                "`glasshouse ingest commitments --wayback`, then `glasshouse engine build`."]

    def _policy_owner_note(self, iid, adviser) -> list[str]:
        info = self.advisers_of(iid) if iid else None
        if info and info["multi"] and not adviser:
            return [f"Each document belongs to ONE adviser ({', '.join(info['known'])}); see "
                    "`adviser` on every row. A policy may only be set against votes cast by "
                    "the adviser that published it."]
        return []

    def policy_search(self, query: str, institution: str | None = None, limit: int = 40,
                      adviser=None) -> dict:
        """Full-text search of archived policy sentences. Each hit says which
        version it is in, so presence and absence over time can be read off."""
        w, p = "policy_fts MATCH ?", [query]
        if institution:
            w += " AND s.institution_id = ?"
            p.append(self._inst(institution))
        sc = self._scope(institution, adviser)
        if sc:
            w += " AND pv.adviser = ?"
            p.append(sc)
        rows = self.db.execute(
            f"""SELECT s.sentence_id, s.commitment_id, s.institution_id, s.text,
                       pv.doc_label, pv.captured, pv.authored, pv.url, pv.wayback_url,
                       pv.adviser
                FROM policy_fts JOIN policy_sentences s ON s.sentence_id = policy_fts.rowid
                JOIN policy_versions pv ON pv.commitment_id = s.commitment_id
                WHERE {w} ORDER BY s.institution_id, pv.captured, s.seq LIMIT ?""",
            p + [limit]).fetchall()
        return _env("policy_search", _clean(query=query, institution=institution,
                                            adviser=adviser),
                    [dict(r) for r in rows],
                    [*self._notes(institution), *self._no_text_notes(),
                     *(["Hits carry the `adviser` whose policy they are: never pair a hit "
                        "with votes cast by a different adviser."]
                       if any(r["adviser"] for r in rows) else []),
                     "A sentence missing from a later version may have been reworded, not "
                     "dropped — check with policy_diff before saying it was removed."])

    def policy_diff(self, institution: str, from_id: int, to_id: int,
                    pattern: str | None = None) -> dict:
        """Sentences present in one version and not the other, verbatim."""
        iid = self._inst(institution)
        vs = {r["commitment_id"]: dict(r) for r in self.db.execute(
            "SELECT * FROM policy_versions WHERE institution_id=? AND commitment_id IN (?,?)",
            (iid, from_id, to_id))}
        if len(vs) != 2:
            raise ValueError("both ids must be policy versions of this institution "
                             "(see policy_versions)")
        if vs[from_id]["doc_label"] != vs[to_id]["doc_label"]:
            raise ValueError("these are two different documents, not two versions of one")

        def load(cid):
            return {diff_key(r["text"]): r["text"] for r in self.db.execute(
                "SELECT text FROM policy_sentences WHERE commitment_id=?", (cid,))}
        a, b = load(from_id), load(to_id)
        rx = re.compile(pattern, re.IGNORECASE) if pattern else None
        keep = (lambda s: bool(rx.search(s))) if rx else (lambda s: True)
        removed = [t for n, t in a.items() if n not in b and keep(t)]
        added = [t for n, t in b.items() if n not in a and keep(t)]
        return _env("policy_diff", {"institution": iid, "from_id": from_id, "to_id": to_id,
                                    "pattern": pattern},
                    {"from": vs[from_id], "to": vs[to_id],
                     "removed": removed, "added": added,
                     "counts": {"removed": len(removed), "added": len(added)}},
                    [*self._notes(iid), *self._no_text_notes([from_id, to_id]),
                     "`pattern` is a case-insensitive REGEX filter (policy_search's "
                     "`query` is full-text syntax; they differ).",
                     "Footnote renumbering and digit-only changes are ignored.",
                     "Sentence-level diff of extracted PDF text. A sentence that was "
                     "reflowed or lightly reworded appears as one removal plus one "
                     "addition: read both lists before calling anything a deletion.",
                     "Compare adjacent versions; a diff across many years mixes many edits."]
                    + (["`pattern` filters BOTH lists. A replacement sentence that does "
                        "not contain the pattern word is hidden, so a rewording can look "
                        "like a removal: re-run without `pattern`, or search the later "
                        "version for the rest of the sentence, before writing 'removed'."]
                       if pattern else []))

    def policy_in_force(self, institution: str, date: str, adviser=None,
                        doc_label=None) -> dict:
        """The latest version demonstrably public on `date` (ISO). For an
        institution whose funds are voted by several advisers, name the document
        (`doc_label`) or the `adviser`: picking one for you would be a guess."""
        if not _iso(date, "date"):
            raise ValueError("policy_in_force needs a date, YYYY-MM-DD")
        iid = self._inst(institution)
        info = self.advisers_of(iid)
        if info["multi"] and not (adviser or doc_label):
            raise ValueError(
                f"{iid} has policies from different advisers ({', '.join(info['known'])}): "
                "pass adviser= or doc_label= (see policy_versions)")
        sc = self._scope(iid, adviser)
        self._need_policy(iid, sc)
        extra, xp = "", []
        if sc:
            extra += " AND pv.adviser = ?"
            xp.append(sc)
        if doc_label:
            labels = {r[0] for r in self.db.execute(
                "SELECT DISTINCT doc_label FROM policy_versions WHERE institution_id=?", (iid,))}
            if doc_label not in labels:
                raise ValueError(f"{iid} has no document {doc_label!r}; "
                                 f"documents: {', '.join(sorted(labels))}")
            extra += " AND pv.doc_label = ?"
            xp.append(doc_label)
        wanted = {r[0] for r in self.db.execute(
            f"SELECT commitment_id FROM policy_versions pv WHERE institution_id=?{extra}", (iid, *xp))}
        last = [r[-1] for _, vs in sorted(_by_document(self.db.execute(
            "SELECT * FROM policy_versions WHERE institution_id=? AND captured <= ?",
            (iid, date))).items()) if (r := _reigns(vs))]
        last = [{k: x for k, x in v.items() if k != "until"} for v in last if v["commitment_id"] in wanted]
        rows = [v for v in last if v["n_sentences"] >= READABLE_MIN]
        blank = [v for v in last if v["n_sentences"] < READABLE_MIN]
        for r in rows:
            r["readable"] = True
            r["days_since_capture"] = (datetime.fromisoformat(date)
                                       - datetime.fromisoformat(r["captured"])).days
        none = not rows
        result = {"versions": rows, "none_in_force": none,
                  "reason": ("no readable archived version of the selected document(s) was "
                             f"captured on or before {date}: the record cannot say what the "
                             "policy was then") if none else None}
        return _env("policy_in_force", _clean(institution=iid, date=date, adviser=adviser,
                                              doc_label=doc_label), result,
                    [*self._notes(iid),
                     *[f"{v['doc_label']}: a newer version was public by {v['captured']} and its archived "
                       "copy cannot be read. What the policy said on this day is not known." for v in blank],
                     "`none_in_force: true` means no readable archived version predates this "
                     "date: the record cannot say what the policy was then. That is an "
                     "absence in the archive, not evidence the manager had no policy.",
                     f"Over ~{GAP_DAYS} `days_since_capture`, later versions probably exist "
                     "that the archive does not hold: do not assert this wording was "
                     "still current.",
                     *[f"{r['doc_label']} applies only to {', '.join(_version_markets(r))} "
                       f"by its own words ({r['markets_evidence']!r}): votes at companies "
                       "elsewhere are not governed by it." for r in rows
                       if _version_markets(r)],
                     *[g for g in (_authored_gap(r) for r in rows) if g]])

    # -- 3. what they did
    def proposals(self, institution=None, theme=None, query=None, company=None, year=None,
                  position=None, include_rollback=False, limit: int = 50,
                  adviser=None) -> dict:
        """List individual proposals and how the manager voted, each cited."""
        join, w, p = self._where(institution=institution, theme=theme, query=query,
                                 company=company, year=year, position=position,
                                 include_rollback=include_rollback, adviser=adviser)
        _, left_out = self._left_out(include_rollback, institution=institution, theme=theme, query=query,
                                     company=company, year=year, adviser=adviser)
        total = self.db.execute(
            f"SELECT COUNT(*) FROM proposals p {join} WHERE {w}", p).fetchone()[0]
        rows = self.db.execute(
            f"SELECT p.* FROM proposals p {join} WHERE {w} "
            "ORDER BY p.meeting_date DESC, p.n_lines DESC LIMIT ?", p + [limit]).fetchall()
        return _env("proposals", _clean(institution=institution, theme=theme, query=query,
                                        company=company, year=year, position=position,
                                        include_rollback=include_rollback, limit=limit,
                                        adviser=adviser),
                    {"matching": total,
                                                   "shown": [self._prop(r) for r in rows]},
                    ["SPLIT means the manager's own funds voted both ways on the same item.",
                     *self._pooled(institution, adviser), *left_out,
                     *self._basis("proposals", "p", join, w, p)])

    def voting_record(self, institution: str, theme=None, query=None, company=None,
                      include_rollback=False, since=None, until=None, adviser=None) -> dict:
        """One manager's record on a theme or free-text query, by year, counted
        per proposal. `support_rate` = FOR / (FOR + AGAINST)."""
        join, w, p = self._where(institution=institution, theme=theme, query=query,
                                 company=company, include_rollback=include_rollback,
                                 since=since, until=until, adviser=adviser)
        raw = self.db.execute(
            f"SELECT p.* FROM proposals p {join} WHERE {w} ORDER BY p.proposal_id", p).fetchall()
        ballots = collapse_ballots(raw)
        rows = [{"year": b["row"]["year"], "position": b["position"],
                 "weight_basis": b["row"]["weight_basis"], "n": 1} for b in ballots]
        years = defaultdict(list)
        for r in rows:
            years[r["year"]].append(r)
        decided = [b for b in ballots if b["position"] in ("FOR", "AGAINST")]
        stated = [b["mgmt_rec"] for b in decided if b["mgmt_rec"] in ("WITH", "AGAINST")]
        unclear, left_out = self._left_out(include_rollback, institution=institution, theme=theme, query=query,
                                           company=company, since=since, until=until, adviser=adviser)
        return _env("voting_record", _clean(institution=institution, theme=theme, query=query,
                                            company=company, since=since, until=until,
                                            include_rollback=include_rollback,
                                            adviser=adviser),
                    {"overall": self._tally(rows, True), **({"direction_unclear": unclear} if unclear else {}),
                     "by_year": {y: self._tally(rs, True) for y, rs in sorted(years.items(),
                                 key=lambda kv: kv[0] or 0)},
                     "against_management": {
                         "count": stated.count("AGAINST"), "of": len(stated),
                         "not_stated_or_mixed": len(decided) - len(stated)},
                     **_collapse_note(len(raw), ballots)},
                    [*self._pooled(institution, adviser),
                     *self._basis("proposals", "p", join, w, p),
                     "Counts are ballots, not fund ballot lines.", SHARE_CLASS_CAVEAT,
                     *self._weighting("proposals", "p", join, w, p),
                     "Use fund_votes() to see which funds.",
                     "`since`/`until` take ISO dates for periods finer than a year.",
                     "`none` includes duplicate cards from contested meetings; it does not "
                     "affect the support rate.",
                     "Rollback detection recognises anti-DEI and anti-climate wording only. "
                     "Other themes (lobbying, human rights) can mix proposals from sponsors "
                     "with opposing aims: read the titles via proposals().",
                     "Rates on fewer than ~20 proposals are anecdote, not pattern.",
                     "Year-to-year change can reflect which proposals were filed, not a "
                     "change of stance. Use peers() to compare on identical proposals."]
                    + ["`against_management` counts ballots voted FOR or AGAINST where the filing says whether that "
                       "went with or against management (`of`; the other such ballots: `not_stated_or_mixed`). "
                       "Split and abstaining ballots are in neither number."]
                    + left_out)

    def _left_out(self, include_rollback=False, **where) -> tuple[dict, list[str]]:
        """What a theme's rates leave out because of its direction: the ballots of unclear direction
        by position, and the sentence that every tool using the theme prints."""
        if not where.get("theme") or include_rollback:
            return {}, []
        join, w, p = self._where(include_rollback=True, **where)
        left = collapse_ballots(self.db.execute(
            f"SELECT p.* FROM proposals p {join} WHERE {w} AND p.oppositional = 1", p).fetchall())
        unclear = [b for b in left if not is_rollback(b["row"]["description"])]
        n = {"items": len(unclear), **{k.lower(): sum(b["position"] == k for b in unclear)
                                       for k in ("FOR", "AGAINST")}}
        return n, [f"Left out of every count here: {len(left) - len(unclear)} votes on proposals asking to "
                   f"roll the theme back, and {n['items']} whose direction is unclear ({n['for']} FOR, "
                   f"{n['against']} AGAINST): few of the theme's usual supporters backed them, so the title "
                   "may hide the opposite request. Say so beside a rate."]

    def peers(self, theme=None, query=None, year=None, min_managers: int = 3,
              since=None, until=None, institution=None, adviser=None) -> dict:
        """Managers compared on the SAME proposals — the control for 'they just
        faced different ballots'. Only proposals at least `min_managers` voted on."""
        join, w, p = self._where(theme=theme, query=query, year=year, since=since,
                                 until=until)
        raw = self.db.execute(
            f"SELECT p.*, {_ENTITY.format('p')} AS ent FROM proposals p {join} WHERE {w} "
            "ORDER BY p.proposal_id", p).fetchall()
        ents = defaultdict(set)
        for r in raw:
            ents[r["ballot_key"]].add(r["ent"])
        prefer = {k: len(v) for k, v in ents.items()}
        ballots = collapse_ballots(raw, prefer)
        find = ballot_linker(ballots)
        sides: dict = defaultdict(lambda: defaultdict(set))
        for b in ballots:
            sides[find(b["row"]["ballot_key"])][b["row"]["ent"]].add(b["position"])
        by_ballot, undecided, mixed = defaultdict(dict), defaultdict(set), defaultdict(set)
        for key, voted in sides.items():
            for ent, seen in voted.items():         # one item may be worded twice: one position, or none
                seen = seen - {"NONE"} or seen
                if len(seen) == 1 and seen <= {"FOR", "AGAINST"}:
                    by_ballot[key][ent], = seen
                elif seen & {"FOR", "AGAINST", "MIXED"}:
                    mixed[key].add(ent)
                else:
                    undecided[key].add(ent)
        # firms, not their advisers, groups or buckets of funds with an unknown adviser
        shared = {k: v for k, v in by_ballot.items()
                  if len({e.split("/")[0] for e in v if e.partition("/")[2] not in CATCH_ALL}) >= min_managers}
        same = defaultdict(lambda: {"rates": [], "managers": set()})
        out = defaultdict(lambda: {"shared_proposals": 0, "for": 0, "with_majority": 0,
                                   "alone_against": 0, "alone_for": 0,
                                   "split_or_unvoted_not_counted": 0,
                                   "mixed_not_counted": 0})
        for key, votes in shared.items():
            known = {e: x for e, x in votes.items() if e.partition("/")[2] not in CATCH_ALL}
            for iid, pos in votes.items():
                pool = [*(x for e, x in known.items() if e != iid), pos]      # the known managers and this one
                n_for = pool.count("FOR")
                maj = "FOR" if n_for * 2 > len(pool) else "AGAINST" if n_for * 2 < len(pool) else None
                o = out[iid]
                o["shared_proposals"] += 1
                o["for"] += pos == "FOR"
                o["with_majority"] += pos == maj
                o["alone_against"] += pos == "AGAINST" and n_for == len(pool) - 1
                o["alone_for"] += pos == "FOR" and n_for == 1
                others = defaultdict(list)          # one voice per firm, however many advisers it has
                for e, x in known.items():
                    if e.split("/")[0] != iid.split("/")[0]:
                        others[e.split("/")[0]].append(x == "FOR")
                if others:
                    same[iid]["rates"].append(statistics.fmean(
                        statistics.fmean(v) for v in others.values()))
                    same[iid]["managers"] |= set(others)
            for iid in undecided.get(key, ()):
                out[iid]["split_or_unvoted_not_counted"] += 1
            for iid in mixed.get(key, ()):
                out[iid]["mixed_not_counted"] += 1
        for iid, o in out.items():
            rates = same[iid]["rates"]
            # the only comparison over identical proposals: how the others voted on exactly
            # the proposals this manager voted on, averaged per proposal, each firm once
            o["others_on_same_proposals"] = {
                "proposals": len(rates), "managers": len(same[iid]["managers"]),
                "support_rate": round(sum(rates) / len(rates), 4) if rates else None}
            o["support_rate"] = (round(o["for"] / o["shared_proposals"], 4)
                                 if o["shared_proposals"] else None)
        table = dict(sorted(out.items(), key=lambda kv: (kv[1]["support_rate"] is None,
                                                         kv[1]["support_rate"] or 0)))
        peer_median = self._peer_median(table, self._inst(institution))
        table = self._only_group(table, institution, adviser)
        return _env("peers", _clean(theme=theme, query=query, year=year, since=since,
                                    until=until, min_managers=min_managers,
                                    institution=institution, adviser=adviser),
                    {"shared_proposals": len(shared), "candidate_proposals": len(by_ballot),
                     "managers": table, "peer_median": peer_median,
                     **_collapse_note(len(raw), ballots)},
                    [*_ENTITY_NOTE, SHARE_CLASS_CAVEAT, *self._basis("proposals", "p", join, w, p),
                     *self._left_out(theme=theme, query=query, year=year, since=since, until=until)[1],
                     "`peer_median.rule` states which rows enter the peer median; cite "
                     "`peer_median.rate`, never a median computed by hand from `managers`.",
                     "Proposals are matched across managers by company, meeting date and "
                     "wording. Matching is strict, so some identical proposals go "
                     "unmatched; no two different proposals are merged.",
                     "Each manager's rate covers only the shared proposals IT voted on, so "
                     "rows are NOT over identical sets and neither is `peer_median`: compare "
                     "`support_rate` with that row's `others_on_same_proposals`.",
                     "`split_or_unvoted_not_counted` proposals are outside that manager's "
                     "rate; if it is large relative to `shared_proposals`, say so."])

    def _peer_median(self, table: dict, target_iid) -> dict:
        """Median support_rate over comparable advisers, by the S3 definition: catch-all
        entities out, a peer needs >= screens.MIN_OVERLAP shared proposals, each voting
        adviser key once (`screens.firm_of`: separate guideline documents of one institution,
        e.g. DFA, DFA_SOCIAL, DFA_SUSTAINABILITY, stay separate peers; only one adviser key
        filed under several institutions collapses, to the entity with most shared proposals). The target institution's own rows, and
        any entity of the same firm, are excluded."""
        from . import screens  # lazy: screens imports this module
        firm_keys = screens._firm_keys(self)
        floor = screens.MIN_OVERLAP
        own = {screens.firm_of(e, firm_keys) for e in table
               if target_iid and screens._split_entity(e)[0] == target_iid}
        eligible = [(e, v) for e, v in table.items()
                    if v["support_rate"] is not None and not screens.is_catch_all(e)
                    and v["shared_proposals"] >= floor
                    and not (target_iid and screens._split_entity(e)[0] == target_iid)
                    and screens.firm_of(e, firm_keys) not in own]
        keep: dict[str, tuple] = {}
        for e, v in sorted(eligible, key=lambda x: (-x[1]["shared_proposals"], x[0])):
            keep.setdefault(screens.firm_of(e, firm_keys), (e, v))
        rates = [v["support_rate"] for _, v in keep.values()]
        return {"rate": round(statistics.median(rates), 4) if rates else None,
                "n_peers": len(rates), "peers": sorted(e for e, _ in keep.values()),
                "rule": f"median of each comparable adviser's support_rate; excludes "
                        f"catch-all entities ({', '.join(sorted(CATCH_ALL))}), requires "
                        f">= {floor} shared proposals, counts each voting adviser key once "
                        "(an adviser key filed under several institutions: the entity with most "
                        "shared proposals; separate guideline documents of one institution "
                        "stay separate peers), excludes the target institution's "
                        "own firm when `institution` is given; same definition as screen S3"}

    def ballot(self, proposal_id: int) -> dict:
        """One proposal: how every tracked manager voted on it."""
        r = self.db.execute("SELECT * FROM proposals WHERE proposal_id=?",
                            (proposal_id,)).fetchone()
        if not r:
            raise ValueError(f"no proposal {proposal_id}")
        rows = self.db.execute("SELECT * FROM proposals WHERE ballot_key=? "
                               "ORDER BY institution_id, adviser", (r["ballot_key"],)).fetchall()
        return _env("ballot", {"proposal_id": proposal_id}, [self._prop(x) for x in rows],
                    [*(_ENTITY_NOTE if any(x["adviser"] for x in rows) else []),
                     "Only votes filed under this wording. A manager that worded the item differently is "
                     "missing here, so an absent name does not mean it did not vote: see company()."])

    # -- 4. say against do
    def say_vs_do(self, institution: str, query: str, theme: str | None = None,
                  adviser=None) -> dict:
        """Policy sentences matching `query`, by version, beside the voting
        record for the period each version was the one in force. For an
        institution whose funds are voted by several advisers, `adviser` is
        required: only that adviser's policy documents are set against only that
        adviser's votes."""
        iid = self._inst(institution)
        sc = self._need_adviser(iid, adviser, "say_vs_do")
        self._need_policy(iid, sc)
        docs = _by_document(self.db.execute(
            "SELECT * FROM policy_versions WHERE institution_id=? " + ("AND adviser=? " if sc else ""),
            (iid, *([sc] if sc else []))))
        reigns = [v for vs in docs.values() for v in _reigns(vs)]
        vers = sorted((v for v in reigns if v["n_sentences"] >= READABLE_MIN), key=lambda v: v["captured"])
        last_vote = self.db.execute(
            "SELECT MAX(meeting_date) FROM proposals WHERE institution_id=?"
            + (" AND adviser=?" if sc else ""), (iid, *([sc] if sc else []))).fetchone()[0]
        out = []
        scoped, unscoped = set(), set()
        for v in vers:
            until = v["until"] or "9999-12-31"
            said = [r["text"] for r in self.db.execute(
                """SELECT s.text FROM policy_fts JOIN policy_sentences s
                   ON s.sentence_id = policy_fts.rowid
                   WHERE policy_fts MATCH ? AND s.commitment_id=? ORDER BY s.seq LIMIT 8""",
                (query, v["commitment_id"]))]
            join, w, p = self._where(institution=iid, theme=theme,
                                     query=None if theme else query, adviser=sc)
            raw = self.db.execute(
                f"SELECT p.* FROM proposals p {join} WHERE {w} "
                "AND p.meeting_date >= ? AND p.meeting_date < ? ORDER BY p.proposal_id",
                p + [v["captured"], until]).fetchall()
            mk = _version_markets(v)
            unknown = sum(1 for r in raw if not r["isin_country"])
            if mk:
                kept = [r for r in raw if _in_markets(r, mk)]
                n_out, raw = len(raw) - len(kept), kept
                scoped.add(tuple(mk))
            else:
                n_out = 0
                unscoped.add(v["doc_label"])
            bl = collapse_ballots(raw)
            did = [{"position": b["position"], "n": 1} for b in bl]
            end = until if not until.startswith("9999") else (last_vote or v["captured"])
            days = (datetime.fromisoformat(end) - datetime.fromisoformat(v["captured"])).days
            out.append({"commitment_id": v["commitment_id"], "doc_label": v["doc_label"],
                        "in_force_from": v["captured"],
                        "in_force_until": None if until.startswith("9999") else until,
                        "window_days": days, "archive_gap": days > GAP_DAYS,
                        "markets": mk or None,
                        "said": said, "did": self._tally(did),
                        "out_of_scope": n_out, "unknown_country": unknown,
                        **_collapse_note(len(raw), bl)})
        jb, wb, pb = self._where(institution=iid, theme=theme,
                                 query=None if theme else query, adviser=sc)
        uncovered = []
        if vers:
            first = min(v["captured"] for v in vers)
            join, w, p = self._where(institution=iid, theme=theme,
                                     query=None if theme else query, adviser=sc)
            n = self.db.execute(f"SELECT COUNT(*) FROM proposals p {join} WHERE {w} "
                                "AND p.meeting_date < ?", p + [first]).fetchone()[0]
            if n:
                uncovered.append(
                    f"{n} proposal{'s' if n != 1 else ''} voted"
                    f"{' by ' + sc if sc else ''} before the first archived text ({first}) "
                    "are set against no version: the record cannot say what the policy "
                    "was when they were cast.")
        uncovered += [f"{v['doc_label']}: the version archived on {v['captured']} cannot be read; votes from "
                      f"then{' to ' + v['until'] if v['until'] else ' on'} are set against no text."
                      for v in reigns if v["n_sentences"] < READABLE_MIN]
        return _env("say_vs_do", _clean(institution=iid, query=query, theme=theme,
                                        adviser=adviser), out,
                    [*self._notes(iid), *uncovered,
                     *_scope_notes(scoped, unscoped),
                     *self._left_out(institution=iid, theme=theme, adviser=sc)[1],
                     *self._basis("proposals", "p", jb, wb, pb), SHARE_CLASS_CAVEAT,
                     *[g for g in (_authored_gap(v) for v in vers) if g],
                     *([f"Scoped to adviser {sc}: only that adviser's policy documents and "
                        "only votes cast by its funds."] if sc else []),
                     "Each vote is set only against the version public on the meeting date.",
                     "`archive_gap: true` means no capture for over a year: versions "
                     "almost certainly exist that the archive lacks, so votes late in "
                     "that window are NOT evidence against this wording. Do not build a "
                     "claim on a gapped window.",
                     "An empty `said` means the query matched nothing in that version — "
                     "check the wording with policy_search before reading it as silence.",
                     "`in_force_from` is a capture date, so the true window starts earlier; "
                     "votes just before it are attributed to the previous version.",
                     "A sentence matching the query is not necessarily a commitment. Read "
                     "it: 'we may consider' binds nothing.",
                     "This shows co-occurrence. It cannot show why a manager voted as it did."])

    def reversals(self, institution: str, theme=None, query=None, company=None,
                  adviser=None) -> dict:
        """The same proposal at the same company, voted one way one year and the
        other way a later year."""
        join, w, p = self._where(institution=institution, theme=theme, query=query,
                                 company=company, adviser=adviser)
        rows = self.db.execute(
            f"SELECT p.* FROM proposals p {join} WHERE {w} "
            "ORDER BY p.meeting_date, p.proposal_id", p).fetchall()
        # one ballot per item however many share classes it was filed under; classes
        # voted differently (MIXED) or not FOR/AGAINST are never paired
        ballots = collapse_ballots(rows)
        n_rows = len(rows)
        rows = [{**dict(b["row"]), "position": b["position"]} for b in ballots
                if b["position"] in ("FOR", "AGAINST") and _names_a_subject(b["row"]["description"])
                and not _ELECTION.search(b["row"]["description"] or "")]
        # Titles drift a little year to year ("Report on Political Spending" /
        # "Political Contributions Disclosure"), so within one company a later
        # proposal is paired with its closest earlier one by shared title words.
        by_company = defaultdict(list)
        for r in rows:
            who, _date, toks = r["ballot_key"].split("|", 2)
            # one adviser's vote is never paired with another adviser's
            by_company[(r["adviser"], who)].append((r, set(toks.split())))
        out = []
        for items in by_company.values():
            for i, (b, tb) in enumerate(items):
                best, score = None, 0.0
                for a, ta in items[:i]:
                    if a["year"] == b["year"] or not (ta | tb):
                        continue
                    j = len(ta & tb) / len(ta | tb)
                    if a["oppositional"] != b["oppositional"] or not _same_subject(a, b):
                        continue        # "adopt" one year, "rescind" the next: opposite asks
                    if any(ch.isdigit() for t in ta ^ tb for ch in t):
                        continue        # "at 15 directors", "at 19": another question
                    if j > score or (j == score and best is not None
                                     and a["meeting_date"] > best["meeting_date"]):
                        best, score = a, j
                if best is not None and score >= 0.6 and best["position"] != b["position"]:
                    out.append({"from": self._prop(best), "to": self._prop(b),
                                "title_similarity": round(score, 2)})
        f2a = sum(1 for x in out if x["from"]["position"] == "FOR")
        out = {"summary": {"pairs": len(out), "for_to_against": f2a,
                           "against_to_for": len(out) - f2a},
               "pairs": out, **_collapse_note(n_rows, ballots)}
        return _env("reversals", _clean(institution=institution, theme=theme, query=query,
                                        company=company, adviser=adviser), out,
                    [*self._pooled(institution, adviser),
                     SHARE_CLASS_CAVEAT, *self._basis("proposals", "p", join, w, p),
                     *self._left_out(institution=institution, theme=theme, query=query, company=company,
                                     adviser=adviser)[1],
                     "Matched on company and the proposal title's significant words. The "
                     "two proposals can differ in substance or sponsor behind a similar "
                     "title, and the company may have changed what it discloses: read "
                     "both proxy statements before calling this a change of stance.",
                     "Check ballot() on each side: if peers moved the same way, the "
                     "proposal changed, not this manager."])

    # -- directors
    def _dwhere(self, *, institution=None, company=None, year=None, since=None, until=None,
                position=None, country=None, adviser=None):
        w, p = ["1=1"], []
        if institution:
            w.append("d.institution_id = ?")
            p.append(self._inst(institution))
        sc = self._scope(institution, adviser)
        if sc:
            w.append("d.adviser = ?")
            p.append(sc)
        if company:
            sql, args = self._company_sql("d", company)
            w.append(sql)
            p += args
        if year:
            w.append("d.year = ?")
            p.append(int(year))
        if _iso(since, "since"):
            w.append("d.meeting_date >= ?")
            p.append(since)
        if _iso(until, "until"):
            w.append("d.meeting_date <= ? AND d.meeting_date GLOB '[12][0-9][0-9][0-9]-*'")
            p.append(until)
        if position:
            w.append("d.position = ?")
            p.append(position.upper())
        c = _country(country)
        if c:
            w.append(c[0])
            p += c[1]
        return " AND ".join(w), p

    def _unmatched_country(self, country, table="director_votes") -> list[str]:
        """A well-formed code that no indexed item carries is almost always a
        wrong code (UK for GB), not a market with no votes: say so, never raise."""
        c = _country(country)
        if not c or not c[1]:
            return []
        known = {r[0] for r in self.db.execute(
            f"SELECT DISTINCT isin_country FROM {table} WHERE isin_country IS NOT NULL")}
        if any(code in known for code in c[1]):
            return []
        return [f"`country` {str(country).strip().upper()!r} matches no item in the index. "
                "ISIN prefixes are ISO 3166 country codes (GB, not UK); a valid country "
                "with no votes also gives an empty result."]

    def _dexcluded(self, country, *, only_used_by_peers=False, table="director_votes",
                   noun="nominee", **filters) -> list[str]:
        """Caveats for a country-filtered query: how many items the query's OTHER
        filters matched that had no usable ISIN country (so the filter dropped
        them), and what the country means. `only_used_by_peers` restricts the
        count to items director_peers would otherwise have used (a meeting key
        and a FOR/AGAINST position), so its figure is the true count for it."""
        if country is None:
            return []
        w, p = self._dwhere(**filters)
        if only_used_by_peers:
            w += " AND d.meeting_key != '' AND d.position IN ('FOR','AGAINST')"
        n = self.db.execute(
            f"SELECT COUNT(*) FROM {table} d WHERE {w} AND d.isin_country IS NULL",
            p).fetchone()[0]
        return [f"{n} {noun} {'item was' if n == 1 else 'items were'} excluded for lacking an "
                "ISIN with a usable country (missing, malformed, or fund lines that "
                "disagreed): the country filter cannot say where those companies are.",
                "`country` is the country that issued the ISIN, not where the company is "
                "run: Cayman- or Bermuda-registered companies (KY, BM) are non-US here "
                "even when run from the US.",
                *self._unmatched_country(country, table)]

    @staticmethod
    def _dtally(t: dict) -> dict:
        # `opposed` = AGAINST/WITHHOLD only; its rate is over FOR + AGAINST.
        # `not_supported` = AGAINST/WITHHOLD + ABSTAIN; its rate is over FOR + AGAINST +
        # ABSTAIN. SPLIT (funds disagreeing) and NONE are in neither numerator nor
        # either rate's denominator, exactly as for `opposed`.
        decided = t["FOR"] + t["AGAINST"]
        ns = t["AGAINST"] + t["ABSTAIN"]
        return {"nominees": t["FOR"] + t["AGAINST"] + t["SPLIT"] + t["ABSTAIN"] + t["NONE"],
                "for": t["FOR"], "opposed": t["AGAINST"], "split": t["SPLIT"],
                "abstain": t["ABSTAIN"], "none": t["NONE"],
                "opposition_rate": round(t["AGAINST"] / decided, 4) if decided else None,
                "not_supported": ns,
                "non_support_rate": (round(ns / (decided + t["ABSTAIN"]), 4)
                                     if decided + t["ABSTAIN"] else None),
                "meetings": t["meetings"], "meetings_with_opposition": t["opp_meetings"],
                "meetings_with_non_support": t["ns_meetings"]}

    @staticmethod
    def _coding_shift(parts: dict) -> list[str]:
        """The prominent caveat for a result that lists several periods of one
        group. `parts` maps a period label to (abstain, not_supported). A filer may
        record a withheld vote as WITHHOLD (counted in `opposed`) or as ABSTAIN
        (not), and a change of filing agent changes that. If the abstain share of
        not_supported moves by more than 15 points between two periods, and one of
        them holds at least 30 abstain items, `opposed` is not comparable. So too
        when abstain vanishes: one period holds at least 30 abstain items and
        another, with at least 30 not_supported, holds none (a category that
        disappears is a recording change even when its share was small)."""
        shares = {k: a / ns for k, (a, ns) in parts.items() if ns}
        if len(shares) < 2 or max(a for a, _ in parts.values()) < _CODING_MIN_ABSTAIN:
            return []
        vanished = any(a == 0 and ns >= _CODING_MIN_ABSTAIN for a, ns in parts.values())
        if not vanished and max(shares.values()) - min(shares.values()) <= _CODING_SHIFT_POINTS:
            return []
        counts = "; ".join(f"{k}: {a} abstain of {ns} not_supported ({a / ns:.0%})"
                           for k, (a, ns) in parts.items() if ns)
        return [f"{CODING_SHIFT}: the filer's coding of withheld votes appears to differ "
                f"between these periods ({counts}). `opposed` and `opposition_rate` are "
                "NOT comparable across them: a withheld vote is counted as opposed in one "
                "and as abstain in another. Compare `not_supported` and `non_support_rate`."]

    _DIRECTOR_CAVEATS = [
        "Covers management's nominees only (N-PX source ISSUER, category DIRECTOR "
        "ELECTIONS). Where a filing shows that rivals stood for the board of a US company, that "
        "election is left out here and in proposals(); its lines are in the votes table.",
        "`opposed` = AGAINST or WITHHOLD, weighted across the funds on file as stated below. "
        "ABSTAIN is counted separately, though in some markets it is the only way to "
        "oppose a nominee, and in US plurality elections withhold vs abstain is a filer's "
        "coding choice in N-PX that the filings do not define: ABSTAIN may be how a filer "
        "records a withheld vote. `not_supported` = opposed + abstain and "
        "`non_support_rate` = not_supported / (for + opposed + abstain) are immune to that "
        "choice; SPLIT and NONE items are in neither figure, as for `opposed`.",
        "The record never says WHY a nominee was opposed: board diversity, "
        "overboarding, pay, attendance and independence all look identical here. "
        "A change in the rate is not evidence about any one reason.",
        "Counts are ballot items as each filer worded them; a slate voted as one "
        "item counts once. Non-US meetings are included: narrow with country= "
        "(US, US,CA or non-US) or company=.",
        "Year-to-year change can reflect which companies the funds held.",
        LEGACY_UNCATEGORISED]

    def _dcaveats(self, w: str, p: list) -> list[str]:
        """The director caveats plus the weighting actually present in these rows."""
        return [*self._DIRECTOR_CAVEATS, *self._matched("director_votes", "d", "", w, p),
                *self._weighting("director_votes", "d", "", w, p)]

    def _dtotal(self, w: str, p: list, table="director_votes") -> dict:
        years = self._dyears(w, p, table)
        total: dict = defaultdict(int)
        for t in years.values():
            for k, n in t.items():
                total[k] += n
        return total

    def _dyears(self, w: str, p: list, table="director_votes") -> dict:
        years: dict = defaultdict(lambda: defaultdict(int))
        for r in self.db.execute(
                f"SELECT d.year, d.position, COUNT(*) n FROM {table} d WHERE {w} "
                "GROUP BY d.year, d.position", p):
            years[r["year"]][r["position"]] += r["n"]
        for r in self.db.execute(
                f"""SELECT year, COUNT(*) m, SUM(opp > 0) om, SUM(ns > 0) nm FROM (
                        SELECT d.year, SUM(d.position='AGAINST') opp,
                               SUM(d.position IN ('AGAINST','ABSTAIN')) ns
                        FROM {table} d
                        WHERE {w} GROUP BY d.year, d.cusip, d.issuer_name, d.meeting_date)
                    GROUP BY year""", p):
            years[r["year"]]["meetings"] = r["m"]
            years[r["year"]]["opp_meetings"] = r["om"] or 0
            years[r["year"]]["ns_meetings"] = r["nm"] or 0
        return years

    _BUCKETS = (("US", "d.isin_country = 'US'"),
                ("non-US", "d.isin_country IS NOT NULL AND d.isin_country != 'US'"),
                ("unknown", "d.isin_country IS NULL"))

    def director_record(self, institution: str, company=None, since=None, until=None,
                        country=None, adviser=None) -> dict:
        """How often one manager opposed management's board nominees, by year,
        counted per nominee item and per meeting. Without `country`, also split
        into US / non-US / unknown by the country that issued the ISIN."""
        w, p = self._dwhere(institution=institution, company=company, since=since,
                            until=until, country=country, adviser=adviser)
        years = self._dyears(w, p)
        out = {"overall": self._dtally(self._dtotal(w, p)),
               "by_year": {y: self._dtally(t) for y, t in
                           sorted(years.items(), key=lambda kv: kv[0] or 0)}}
        caveats = [*self._pooled(institution, adviser), *self._dcaveats(w, p),
                   *self._basis("director_votes", "d", "", w, p),
                   *self._coding_shift({y: (t["ABSTAIN"], t["AGAINST"] + t["ABSTAIN"])
                                        for y, t in years.items()})]
        if country is None:
            out["by_country"] = {
                name: self._dtally(self._dtotal(f"{w} AND {cond}", p))
                for name, cond in self._BUCKETS}
            caveats.append(
                "`by_country` splits by the country that issued the ISIN, not where the "
                "company is run; `unknown` = no usable ISIN. Nominee counts add up to "
                "`overall`; a meeting with items in two groups is counted in both.")
        else:
            caveats += self._dexcluded(country, institution=institution, company=company,
                                       since=since, until=until, adviser=adviser)
        return _env("director_record", _clean(institution=institution, company=company,
                                              since=since, until=until, country=country,
                                              adviser=adviser),
                    out, caveats)

    _PAY_CAVEATS = [
        "Covers management's say-on-pay items only (N-PX category SECTION 14A SAY-ON-PAY "
        "VOTES): advisory votes to approve executive compensation, and non-US remuneration "
        "report / policy votes the filer filed under that category. Pay votes the filer "
        "filed under COMPENSATION (equity plans, director fees) are not here.",
        "`opposed` = AGAINST or WITHHOLD, `abstain` counted apart; `not_supported` = "
        "opposed + abstain and `non_support_rate` is immune to how a filer codes a "
        "withheld vote. `opposition_rate` is over for + opposed. SPLIT and NONE items "
        "are in neither figure. One item per ballot line: funds voting alike count once.",
        "Say-on-pay FREQUENCY items (how often to hold the vote: 1, 2 or 3 years) are NOT "
        "for/against votes and are excluded from every count and rate; they are reported "
        "only as `frequency_items`.",
        "The record never says WHY pay was opposed. Year-to-year change can reflect which "
        "companies the funds held. Non-US meetings are included: narrow with country= "
        "(US, US,CA or non-US) or company=.",
        LEGACY_UNCATEGORISED]

    def pay_record(self, institution: str, company=None, year=None, since=None, until=None,
                   country=None, adviser=None) -> dict:
        """How often one manager opposed management's say-on-pay items, by year,
        counted per ballot item and per meeting (frequency items excluded)."""
        f = {"institution": institution, "company": company, "year": year,
             "since": since, "until": until, "country": country, "adviser": adviser}
        w, p = self._dwhere(**f)
        wa = f"{w} AND d.kind = 'approval'"
        years = self._dyears(wa, p, "pay_votes")

        def tally(t: dict) -> dict:
            o = self._dtally(t)
            o["items"] = o.pop("nominees")
            return o

        nfreq = self.db.execute(
            f"SELECT COUNT(*) FROM pay_votes d WHERE {w} AND d.kind = 'frequency'",
            p).fetchone()[0]
        out = {"overall": tally(self._dtotal(wa, p, "pay_votes")),
               "by_year": {y: tally(t) for y, t in
                           sorted(years.items(), key=lambda kv: kv[0] or 0)},
               "frequency_items": nfreq,
               "merger_items": self.db.execute(
                   f"SELECT COUNT(*) FROM pay_votes d WHERE {w} AND d.kind = 'merger'", p).fetchone()[0]}
        caveats = [*self._pooled(institution, adviser), *self._PAY_CAVEATS,
                   *self._basis("pay_votes", "d", "", wa, p),
                   *self._coding_shift({y: (t["ABSTAIN"], t["AGAINST"] + t["ABSTAIN"])
                                        for y, t in years.items()})]
        if country is not None:
            caveats += self._dexcluded(country, table="pay_votes", noun="say-on-pay",
                                       **{k: v for k, v in f.items() if k != "country"})
        return _env("pay_record", _clean(**f), out, caveats)

    def director_votes(self, institution: str, company=None, year=None, position=None,
                       since=None, until=None, limit: int = 60, country=None,
                       adviser=None) -> dict:
        """The nominee items behind director_record(), each with its filing."""
        w, p = self._dwhere(institution=institution, company=company, year=year,
                            since=since, until=until, position=position,
                            country=country, adviser=adviser)
        rows = self.db.execute(
            f"SELECT d.* FROM director_votes d WHERE {w} "
            "ORDER BY d.meeting_date DESC, d.issuer_name, d.director_id LIMIT ?",
            [*p, int(limit)]).fetchall()
        return _env("director_votes", _clean(institution=institution, company=company,
                                             year=year, position=position, since=since,
                                             until=until, limit=limit, country=country,
                                             adviser=adviser),
                    [{"director_id": r["director_id"], "institution": r["institution_id"],
                      "adviser": r["adviser"],
                      "company": r["issuer_name"], "cusip": r["cusip"],
                      "meeting_date": r["meeting_date"], "nominee_item": r["nominee_item"],
                      "position": r["position"], "weight_basis": r["weight_basis"],
                      "fund_lines": {"total": r["n_lines"], "for": r["n_for"],
                                     "against": r["n_against"], "other": r["n_other"]},
                      "accession": r["accession"], "source_url": r["source_url"]}
                     for r in rows],
                    [*self._pooled(institution, adviser), *self._dcaveats(w, p),
                     *self._basis("director_votes", "d", "", w, p),
                     f"At most {limit} rows; raise limit= for more.",
                     *self._dexcluded(country, institution=institution, company=company,
                                      year=year, since=since, until=until,
                                      position=position, adviser=adviser)])

    def director_peers(self, year=None, since=None, until=None, company=None,
                       min_managers: int = 3, country=None, institution=None,
                       adviser=None) -> dict:
        """Managers compared on the SAME shareholder meetings: at how many did
        each oppose at least one management nominee? `institution` (and
        `adviser`) show only that group's row; the figures are unchanged."""
        w, p = self._dwhere(company=company, year=year, since=since, until=until,
                            country=country)
        per: dict = defaultdict(dict)
        for r in self.db.execute(
                f"""SELECT d.meeting_key k, {_ENTITY.format('d')} i, SUM(d.position='FOR') f,
                           SUM(d.position='AGAINST') a,
                           SUM(d.position='ABSTAIN') b
                    FROM director_votes d WHERE {w} AND d.meeting_key != ''
                    GROUP BY d.meeting_key, i""", p):
            if r["f"] + r["a"]:
                per[r["k"]][r["i"]] = (r["f"], r["a"], r["b"])
        shared = {k: v for k, v in per.items() if len(v) >= min_managers}
        out: dict = defaultdict(lambda: {"shared_meetings": 0, "meetings_with_opposition": 0,
                                         "nominees": 0, "opposed": 0, "abstain": 0,
                                         "meetings_with_non_support": 0})
        for votes in shared.values():
            for iid, (f, a, b) in votes.items():
                o = out[iid]
                o["shared_meetings"] += 1
                o["meetings_with_opposition"] += a > 0
                o["meetings_with_non_support"] += a + b > 0
                o["nominees"] += f + a
                o["opposed"] += a
                o["abstain"] += b
        for o in out.values():
            o["opposition_rate"] = round(o["opposed"] / o["nominees"], 4) if o["nominees"] else None
            o["not_supported"] = o["opposed"] + o["abstain"]
            den = o["nominees"] + o["abstain"]
            o["non_support_rate"] = round(o["not_supported"] / den, 4) if den else None
            o["share_of_meetings_with_opposition"] = round(
                o["meetings_with_opposition"] / o["shared_meetings"], 4)
        table = dict(sorted(out.items(), key=lambda kv: -(kv[1]["opposition_rate"] or 0)))
        table = self._only_group(table, institution, adviser)
        return _env("director_peers", _clean(year=year, since=since, until=until,
                                             company=company, min_managers=min_managers,
                                             country=country, institution=institution,
                                             adviser=adviser),
                    {"shared_meetings": len(shared), "candidate_meetings": len(per),
                     "managers": table},
                    [*_ENTITY_NOTE, *self._basis("director_votes", "d", "", w, p),
                     "Meetings are matched by CUSIP and meeting date. Nominee items are "
                     "NOT matched one-to-one: filers word them differently, and one may "
                     "file a slate as a single item, so compare "
                     "`share_of_meetings_with_opposition` before `opposition_rate`.",
                     "`nominees` counts FOR and AGAINST items; `non_support_rate` is "
                     "`not_supported` over `nominees` + `abstain`. A filer that codes "
                     "withheld votes as ABSTAIN shows a low `opposition_rate`: compare "
                     "managers on `non_support_rate` when their `abstain` counts differ.",
                     "Each manager's figures cover only the shared meetings IT voted at.",
                     *self._dcaveats(w, p),
                     *self._dexcluded(country, only_used_by_peers=True, company=company,
                                      year=year, since=since, until=until)])

    def director_panel(self, institution: str, windows: str, country=None,
                       adviser=None) -> dict:
        """The same-companies control: director opposition in each of several
        date windows, restricted to companies the manager voted at in EVERY
        window. `windows` = "2024-01-01:2024-06-30,2025-01-01:2025-06-30"."""
        iid = self._inst(institution)
        sc = self._scope(iid, adviser)
        aw, ap = (" AND d.adviser = ?", [sc]) if sc else ("", [])
        cond = _country(country)
        cw, cp = (f" AND {cond[0]}", cond[1]) if cond else ("", [])
        spans = []
        for part in str(windows).split(","):
            a, _, b = part.strip().partition(":")
            spans.append((_iso(a, "windows start"), _iso(b, "windows end")))
        if len(spans) < 2:
            raise ValueError("`windows` needs at least two start:end spans, comma-separated")
        per = []
        for a, b in spans:
            per.append({r["cusip"]: (r["n"], r["o"], r["b"]) for r in self.db.execute(
                f"""SELECT d.cusip, SUM(d.position IN ('FOR','AGAINST')) n,
                          SUM(d.position='AGAINST') o, SUM(d.position='ABSTAIN') b
                   FROM director_votes d WHERE d.institution_id=? AND d.cusip != ''
                     AND d.meeting_date BETWEEN ? AND ?{cw}{aw} GROUP BY d.cusip""",
                (iid, a, b, *cp, *ap))
                if r["n"]})
        panel = set(per[0]).intersection(*per[1:])
        out = []
        for (a, b), w in zip(spans, per, strict=True):
            n = sum(w[c][0] for c in panel)
            o = sum(w[c][1] for c in panel)
            ab = sum(w[c][2] for c in panel)
            out.append({"since": a, "until": b, "companies_voted": len(w),
                        "nominees": n, "opposed": o,
                        "opposition_rate": round(o / n, 4) if n else None,
                        "abstain": ab, "not_supported": o + ab,
                        "non_support_rate": round((o + ab) / (n + ab), 4) if n + ab else None,
                        "companies_with_opposition": sum(1 for c in panel if w[c][1]),
                        "companies_with_non_support": sum(1 for c in panel
                                                          if w[c][1] + w[c][2])})
        first = {c for c in panel if per[0][c][1]}
        last = {c for c in panel if per[-1][c][1]}
        ns_first = {c for c in panel if per[0][c][1] + per[0][c][2]}
        ns_last = {c for c in panel if per[-1][c][1] + per[-1][c][2]}
        excluded = []
        ors_w = " OR ".join("d.meeting_date BETWEEN ? AND ?" for _ in spans)
        if country is not None:
            ors = ors_w
            n = self.db.execute(
                "SELECT COUNT(*) FROM director_votes d WHERE d.institution_id=? AND "
                f"d.cusip != '' AND d.isin_country IS NULL AND ({ors}){aw}",
                [iid, *[x for span in spans for x in span], *ap]).fetchone()[0]
            excluded = [f"{n} nominee {'item was' if n == 1 else 'items were'} excluded for "
                        "lacking an ISIN with a usable country (missing, malformed, or fund "
                        "lines that disagreed) within these windows.",
                        self._dexcluded(country, institution=institution, adviser=adviser)[1],
                        *self._unmatched_country(country)]
        return _env("director_panel", _clean(institution=institution, windows=windows,
                                             country=country, adviser=adviser),
                    {"companies_in_every_window": len(panel), "windows": out,
                     "opposed_in_first_and_last": len(first & last),
                     "opposed_in_first_only": len(first - last),
                     "opposed_in_last_only": len(last - first),
                     "non_support_in_first_and_last": len(ns_first & ns_last),
                     "non_support_in_first_only": len(ns_first - ns_last),
                     "non_support_in_last_only": len(ns_last - ns_first)},
                    [*self._pooled(institution, adviser),
                     *self._basis("director_votes", "d", "",
                                  f"d.institution_id=? AND d.cusip != ''{cw}{aw} AND ({ors_w})",
                                  [iid, *cp, *ap, *[x for span in spans for x in span]]),
                     *self._coding_shift({f"{x['since']}:{x['until']}":
                                          (x["abstain"], x["not_supported"]) for x in out}),
                     "Companies are matched by CUSIP; a company that changed CUSIP or "
                     "filed none drops out of the panel.",
                     "The companies are constant; the nominees and the funds holding "
                     "them are not.",
                     *self._dcaveats(
                         f"d.institution_id=? AND d.cusip != ''{cw}{aw} AND ({ors_w})",
                         [iid, *cp, *ap, *[x for span in spans for x in span]]),
                     *excluded])

    def fund_votes(self, proposal_id: int, adviser=None) -> dict:
        """The individual fund lines behind one position: which fund series voted
        how, with how many shares, from which filing. A proposal id already
        belongs to one adviser; `adviser`, if given, must agree with it."""
        r = self.db.execute("SELECT * FROM proposals WHERE proposal_id=?",
                            (proposal_id,)).fetchone()
        if not r:
            raise ValueError(f"no proposal {proposal_id}")
        if adviser and adviser != r["adviser"]:
            raise ValueError(f"proposal {proposal_id} was voted by adviser "
                             f"{r['adviser']!r}, not {adviser!r}")
        rules = {}                 # cik -> the registrant's key rules (see normalize_rules)
        if r["adviser"]:
            rules = {x["cik"]: json.loads(x["rules"]) if x["rules"] else
                     {"default": x["adviser"], "history": [], "series": {}}
                     for x in self.db.execute(
                         "SELECT cik, adviser, rules FROM registrants WHERE institution_id=?",
                         (r["institution_id"],))}
        iso = iso_meeting_date("v.meeting_date")
        lines = []
        names: dict[str, str | None] = {}
        meta = self.db.execute("SELECT value FROM meta WHERE key='lost_point_batches'").fetchone()
        lost = json.loads(meta[0]) if meta else []
        # a legacy decision is one printed item: read its number off its first line
        first = self.ledger.execute(
            "SELECT legacy_format IS NOT NULL, proposal_number FROM votes WHERE id=?",
            (r["vote_id"],)).fetchone()
        is_legacy, item_no = bool(first and first[0]), ((first[1] if first else "") or "").strip()

        def series_name(sid):
            """Name of the series from the most recent filing that names it."""
            if sid not in names:
                row = self.ledger.execute(
                    """SELECT fs.name FROM fund_series fs JOIN filings f
                         ON f.accession = fs.accession
                       WHERE fs.series_id=? AND fs.name IS NOT NULL AND fs.name != ''
                       ORDER BY COALESCE(f.filing_date, f.period_of_report, '') DESC,
                                f.accession DESC LIMIT 1""", (sid,)).fetchone()
                names[sid] = row[0] if row else None
            return names[sid]

        for v in self.ledger.execute(
            f"""SELECT v.id, v.vote_series, v.how_voted, v.shares_voted, v.vote_description, v.cusip, v.isin,
                       v.accession, f.cik, f.source_url, v.proposal_number AS pnum,
                       (v.legacy_format IS NOT NULL) AS lg
                FROM votes v JOIN filings f ON f.accession = v.accession
                WHERE f.institution_id=? AND v.is_duplicate=0 AND {NON_LEGACY_VOTE_SQL}
                  AND {proposer_sql()}='SECURITY HOLDER' AND {iso}=?
                  AND UPPER(TRIM(IFNULL(v.cusip,'')))=? AND (?<>'' OR v.issuer_name=?)""",
                (r["institution_id"], r["meeting_date"], r["cusip"], r["cusip"],
                 r["issuer_name"])):
            if r["adviser"] and (resolve_key(rules.get(_norm_cik(v["cik"])),
                                             v["vote_series"], r["meeting_date"], v["cusip"], v["isin"])
                                 or UNLABELLED) != r["adviser"]:
                continue                       # another adviser's fund, another policy
            if bool(v["lg"]) != is_legacy:
                continue                       # the other era's line: never one decision
            if is_legacy and (v["pnum"] or "").strip() != item_no:
                continue                       # another printed item with the same text
            if norm(v["vote_description"]) == norm(r["description"]):
                lines.append({"fund_series": v["vote_series"],
                              "fund_series_name": series_name(v["vote_series"]),
                              "registrant_cik": v["cik"],
                              "how_voted": v["how_voted"], "shares": _shares(v, lost),
                              "accession": v["accession"], "source_url": v["source_url"]})
        tot = defaultdict(float)
        for ln in lines:
            hv = vote_code(ln["how_voted"])
            tot["for" if hv == "FOR" else "against" if hv in ("AGAINST", "WITHHOLD")
                else "other"] += ln["shares"] or 0.0
        return _env("fund_votes", _clean(proposal_id=proposal_id, adviser=adviser),
                    {"proposal": self._prop(r), "lines": lines,
                     "shares": {k: tot[k] for k in ("for", "against", "other")}},
                    [*self._notes(r["institution_id"]),
                     "One fund series can file several lines for one item. Compare the "
                     "same series across years before saying a manager changed its vote: "
                     "a different mix of funds can move the total on its own."])

    def split_scan(self, theme: str, *, institution=None, adviser=None, year=None,
                   since=None, until=None, skip_entity=None) -> dict:
        """Ballots (share classes folded) of one theme on which at least two fund series
        of one entity cast a FOR or AGAINST/WITHHOLD vote, with each series' side. The one
        scan behind `fund_split` and screen S6, so their counts cannot differ. A series
        whose own lines disagree is in `within` and on neither side. `skip_entity(ent)`
        drops catch-all entities (counted in `n_catch`)."""
        names = self.series_names()
        join, w, p = self._where(institution=institution, adviser=adviser, theme=theme,
                                 year=year, since=since, until=until)
        raw = self.db.execute(
            f"SELECT p.*, {_ENTITY.format('p')} ent FROM proposals p {join} "
            f"WHERE {w} ORDER BY p.proposal_id", p).fetchall()
        prefer: dict = defaultdict(set)
        for r in raw:
            prefer[r["ballot_key"]].add(r["ent"])
        cb = collapse_ballots(raw, {k: len(v) for k, v in prefer.items()})
        out = {"ballots": [], "n_catch": 0, "n_dupe": 0, "collapsed": len(raw) - len(cb),
               "mixed": sum(1 for b in cb if b["position"] == "MIXED")}
        keep = []
        for b in cb:
            if skip_entity and skip_entity(b["row"]["ent"]):
                out["n_catch"] += 1
            else:
                keep.append(b)
        pids = {r["proposal_id"]: r for b in keep for r in b["rows"]}
        lines = self.bulk_fund_lines(pids, names)
        seen: set = set()
        for b in sorted(keep, key=lambda b: b["row"]["proposal_id"]):
            r, ent = b["row"], b["row"]["ent"]
            k = (ent, proposal_key(r))
            if k in seen:
                out["n_dupe"] += 1
                continue
            seen.add(k)
            pos: dict = defaultdict(set)
            for row in b["rows"]:
                for ln in lines.get(row["proposal_id"], ()):
                    hv = vote_code(ln["how_voted"])
                    if hv in ("FOR", "AGAINST", "WITHHOLD"):
                        pos[ln["fund_series"]].add("FOR" if hv == "FOR" else "AGAINST")
            f_ids = {s for s, v in pos.items() if v == {"FOR"}}
            a_ids = {s for s, v in pos.items() if v == {"AGAINST"}}
            if len(f_ids) + len(a_ids) < 2:
                continue
            out["ballots"].append({"ent": ent, "row": r, "f_ids": f_ids, "a_ids": a_ids,
                                   "within": {s for s, v in pos.items() if len(v) > 1},
                                   "legacy": r["weight_basis"] == "lines"})
        return out

    def fund_split(self, institution: str, theme: str, since=None, until=None,
                   adviser=None) -> dict:
        """Ballots of one theme on which an institution's fund series voted opposite ways
        (some FOR, some AGAINST), and each series' FOR/AGAINST count on them. Headline
        counts exclude 2022-23 legacy (line-weighted) rows; `with_legacy_*` include them.
        The same scan screen S6 uses."""
        if not theme:
            raise ValueError("fund_split needs a theme")
        scan = self.split_scan(theme, institution=institution, adviser=adviser, since=since,
                               until=until)
        names = self.series_names()
        ents: dict = {}
        for b in scan["ballots"]:
            e = ents.setdefault(b["ent"], {
                "n_ballots": 0, "n_split": 0, "with_legacy_ballots": 0, "with_legacy_split": 0,
                "series": {}, "split_ballots": []})
            split = bool(b["f_ids"] and b["a_ids"])
            e["with_legacy_ballots"] += 1
            e["with_legacy_split"] += split
            if b["legacy"]:
                continue
            e["n_ballots"] += 1
            if not split:
                continue
            e["n_split"] += 1
            for side, ids in (("for", b["f_ids"]), ("against", b["a_ids"])):
                for sid in ids:
                    sr = e["series"].setdefault(sid, {
                        "name": (names.get(sid) or (None,))[0], "for": 0, "against": 0})
                    sr[side] += 1
            e["split_ballots"].append({
                "proposal_id": b["row"]["proposal_id"], "issuer": b["row"]["issuer_name"],
                "meeting_date": b["row"]["meeting_date"], "for": sorted(b["f_ids"]),
                "against": sorted(b["a_ids"])})
        for e in ents.values():
            e["series"] = dict(sorted(e["series"].items()))
            e["split_ballots_listed"] = min(len(e["split_ballots"]), 300)
            e["split_ballots"] = e["split_ballots"][:300]
        return _env("fund_split", _clean(institution=institution, theme=theme, since=since,
                                         until=until, adviser=adviser),
                    {"institution": self._inst(institution), "theme": theme,
                     "entities": dict(sorted(ents.items()))},
                    [*self._notes(institution),
                     *self._left_out(institution=institution, theme=theme, since=since, until=until,
                                     adviser=adviser)[1],
                     "`n_ballots` counts ballots where >= 2 fund series cast a FOR or AGAINST "
                     "vote; `n_split` those where one side voted FOR and another AGAINST. "
                     "Counts exclude legacy rows; `with_legacy_*` include them.",
                     "Pass-through and client-directed voting are not marked in the data and "
                     "cannot be ruled out: a split may reflect clients voting their own shares. "
                     "Screen S6 additionally sets aside splits explained by fund type (index vs "
                     "active, ESG-labelled funds); this tool does not.",
                     "A series whose own lines disagree on a ballot is left out of both sides."])

    def series_names(self) -> dict[str, tuple[str, str]]:
        """series_id -> (name, institution) from the most recent filing that names the
        series (the rule `fund_votes` uses for `fund_series_name`)."""
        latest: dict[str, tuple] = {}
        for r in self.ledger.execute(
                "SELECT fs.series_id sid, fs.name name, f.institution_id iid, "
                "COALESCE(f.filing_date, f.period_of_report, '') d, f.accession acc "
                "FROM fund_series fs JOIN filings f ON f.accession = fs.accession "
                "WHERE fs.name IS NOT NULL AND fs.name != ''"):
            key = (r["d"], r["acc"])
            if r["sid"] not in latest or key > latest[r["sid"]][0]:
                latest[r["sid"]] = (key, r["name"], r["iid"])
        return {sid: (name, iid) for sid, (_, name, iid) in latest.items()}

    def bulk_fund_lines(self, pids, names: dict, series=None) -> dict[int, list]:
        """The fund lines behind each proposal in `pids`.
        Reads the lines recorded at build (`fund_votes` re-reads the ledger, seconds to minutes a
        call, too slow for thousands of proposals); a test pins the two together. Raises
        if the engine predates `proposal_lines`. `series`, if given,
        keeps only those fund series. Returns pid -> lines with fund_series,
        fund_series_name and how_voted."""
        if not self._has("proposal_lines"):
            raise ValueError("this engine was built before `proposal_lines` existed: "
                             "rebuild the engine (glasshouse engine build)")
        return self._lines_from_build(pids, names, series)

    def _lines_from_build(self, pids, names: dict, series=None) -> dict[int, list]:
        """`bulk_fund_lines` from the lines the build recorded under each proposal (exact
        membership, the same lines `_grouped` tallied). There is no ledger-scan fallback:
        matching by issuer name attached a common-stock line to preferred-share
        proposals of the same issuer."""
        want = set(pids)
        out: dict[int, list] = defaultdict(list)
        if series is not None:
            sel = sorted(series)
            cur = self.db.execute(
                "SELECT proposal_id, vote_series, how_voted, shares FROM proposal_lines "
                f"WHERE vote_series IN ({','.join('?' * len(sel))}) ORDER BY rowid", sel) if sel else ()
            rows = (r for r in cur if r[0] in want)
        else:
            ordered = sorted(want)
            rows = (r for i in range(0, len(ordered), 500) for r in self.db.execute(
                "SELECT proposal_id, vote_series, how_voted, shares FROM proposal_lines "
                f"WHERE proposal_id IN ({','.join('?' * len(ordered[i:i + 500]))}) "
                "ORDER BY rowid", ordered[i:i + 500]))
        for pid, ser, how, sh in rows:
            out[pid].append({"fund_series": ser, "how_voted": how, "shares": sh,
                             "fund_series_name": (names.get(ser) or (None,))[0]})
        return out

    def fund_record(self, series_id=None, fund=None, theme=None, year=None,
                    since=None, until=None) -> dict:
        """One fund series' record across ballots in the engine's proposal set: per
        theme, how many items it voted FOR / AGAINST / SPLIT / other, and the proposal
        ids and ballot keys counted. Name the series by `series_id` or by a
        case-insensitive part of its latest name in `fund`. Roll-back proposals are left
        out, as in every theme query; an item filed under two proposal ids counts once."""
        if not (series_id or fund):
            raise ValueError("name the fund: series_id=S000012345 or fund=<part of its name>")
        if theme and theme not in THEMES:
            raise ValueError(f"unknown theme {theme!r}; known: {', '.join(THEMES)}.")
        names = self.series_names()
        found = {sid: v for sid, v in names.items()
                 if (not series_id or sid == series_id)
                 and (not fund or fund.lower() in v[0].lower())}
        if series_id and series_id not in found and not fund:
            ins = {r[0] for r in self.ledger.execute(
                "SELECT DISTINCT f.institution_id FROM votes v JOIN filings f "
                f"ON f.accession = v.accession WHERE v.vote_series=? AND v.is_duplicate=0 "
                f"AND {NON_LEGACY_VOTE_SQL}", (series_id,)) if r[0]}
            found = dict.fromkeys([series_id] if ins else [], (None, sorted(ins)[0] if ins else None))
        if not found:
            raise ValueError(f"no fund series matches series_id={series_id!r} fund={fund!r}")
        if len(found) > 25:
            raise ValueError(f"{len(found)} series match {fund!r}: narrow it or use series_id")
        insts = sorted({v[1] for v in found.values()})
        props: dict[int, dict] = {}
        for t in ([theme] if theme else list(THEMES)):
            join, w, p = self._where(theme=t, year=year, since=since, until=until)
            for r in self.db.execute(
                    f"SELECT p.* FROM proposals p {join} WHERE {w} AND p.institution_id IN "
                    f"({','.join('?' * len(insts))})", [*p, *insts]):
                props.setdefault(r["proposal_id"], dict(r) | {"_themes": set()})["_themes"].add(t)
        lines = self.bulk_fund_lines(props, names, series=set(found))
        rows = []
        for sid, (name, inst) in sorted(found.items()):
            by_theme: dict[str, dict] = {}
            seen: dict[str, set] = defaultdict(set)
            kept: dict[str, dict[tuple, list]] = defaultdict(dict)   # theme -> class key -> items
            for pid in sorted(props):
                mine = [ln for ln in lines.get(pid, ()) if ln["fund_series"] == sid]
                if not mine:
                    continue
                pr = props[pid]
                pos = _series_position(mine)
                key = proposal_key(pr)
                for t in sorted(pr["_themes"]):
                    b = by_theme.setdefault(t, {"for": 0, "against": 0, "split": 0, "other": 0,
                                                "mixed": 0, "ballots": 0,
                                                "collapsed_duplicates": 0,
                                                "share_class_rows_collapsed": 0,
                                                "proposals": []})
                    if key in seen[t]:
                        b["collapsed_duplicates"] += 1
                        continue
                    seen[t].add(key)
                    kept[t].setdefault(share_class_key(pr), []).append((pid, pr, pos))
            for t, classes in kept.items():
                b = by_theme[t]
                for items in classes.values():
                    pid, pr, pos = items[0]
                    poss = {x[2] for x in items}
                    if len(poss) > 1:
                        pos = "MIXED"
                    b[pos.lower()] += 1
                    b["ballots"] += 1
                    b["share_class_rows_collapsed"] += len(items) - 1
                    b["proposals"].append({"proposal_id": pid, "ballot_key": pr["ballot_key"],
                                           "meeting_date": pr["meeting_date"],
                                           "company": pr["issuer_name"], "position": pos,
                                           **({"class_proposal_ids": [x[0] for x in items]}
                                              if len(items) > 1 else {})})
                b["proposals"].sort(key=lambda x: x["proposal_id"])
            rows.append({"series_id": sid, "series_name": name, "institution": inst,
                         "themes": by_theme})
        return _env("fund_record",
                    _clean(series_id=series_id, fund=fund, theme=theme, year=year,
                           since=since, until=until),
                    {"series": rows},
                    ["A series' position on an item is FOR or AGAINST when all its lines "
                     "agree, or the other side carries under 5% of the shares (lines, where no "
                     "share counts were filed); SPLIT when the minority side carries 5% or "
                     "more; `other` when it abstained or filed neither (withhold counts as "
                     "AGAINST).",
                     "Only items tagged with a theme are counted. Proposals asking to roll the theme back, and "
                     "those whose direction is unclear, are left out: say so beside a rate; an item tagged with two themes counts in both rows, so do "
                     "not add themes up. An item filed under two proposal ids counts once "
                     "(`collapsed_duplicates`).",
                     SHARE_CLASS_CAVEAT + " Here the position of a class is the series' own.",
                     "These are the ballots in the engine's proposal set for this fund's "
                     "manager and adviser, not every vote the fund cast; the rate is on "
                     "ballots, not shares. Screen S5 counts only items its siblings also "
                     "voted, so its n can be smaller. The name is the latest filing's."])

    def filers(self, institution: str, adviser=None) -> dict:
        """Which of a manager's fund registrants are on file — how much of the
        manager the vote record actually covers."""
        iid = self._inst(institution)
        rows = [dict(r) for r in self.ledger.execute(
            f"""SELECT f.cik, COUNT(*) AS filings,
                      MIN({iso_meeting_date("f.period_of_report")}) AS first_period,
                      MAX({iso_meeting_date("f.period_of_report")}) AS last_period,
                      (SELECT COUNT(DISTINCT fs.series_id) FROM fund_series fs
                        JOIN filings f2 ON f2.accession = fs.accession
                        WHERE f2.cik = f.cik) AS fund_series
               FROM filings f WHERE f.institution_id=? AND f.form_type LIKE 'N-PX%'
               GROUP BY f.cik ORDER BY filings DESC""", (iid,))]
        names = _registry_names(iid)
        reg = {x["cik"]: x for x in self.db.execute(
            "SELECT * FROM registrants WHERE institution_id=?", (iid,))}
        sc = self._scope(iid, adviser)
        for r in rows:
            k = _norm_cik(r["cik"])
            r["registrant_name"] = names.get(k)
            x = reg.get(k)
            r["adviser"] = (x["adviser"] if x else None) or None
            r["adviser_name"] = x["adviser_name"] if x and x["adviser"] else None
            r["adviser_source"] = x["adviser_source"] if x else None
            r["adviser_verified"] = x["adviser_verified"] if x else None
            rl = json.loads(x["rules"]) if x and x["rules"] else None
            r["adviser_history"] = [{"key": k, "from": lo, "until": hi}
                                    for k, lo, hi in (rl["history"] if rl else [])]
            r["series_overrides"] = len(rl["series"]) if rl else 0
            r["advisers"] = sorted(rule_keys(rl) or ({r["adviser"]} - {None}))
        if sc:
            rows = [r for r in rows if sc in r["advisers"]]
        return _env("filers", _clean(institution=iid, adviser=adviser),
                    {"registrants": len(rows), "filers": rows,
                     "name_source": "config/institutions.yaml npx_ciks (the ledger stores "
                                    "no registrant names); null = no name on record"},
                    [*self._pooled(iid, adviser),
                     "A registrant is one fund trust. Large managers have dozens; this is "
                     "the subset ingested. Different registrants of one group can be "
                     "advised by different entities with their own voting policies.",
                     "`adviser` is who votes the fund's shares, from config/institutions.yaml "
                     "with the prospectus cited in `adviser_source`. null = none on record: "
                     "confirm it from the fund's prospectus before attributing a vote to a "
                     "policy."])

    # -- 5. context
    def company(self, name: str, year: int | None = None, limit: int = 60) -> dict:
        """Every shareholder proposal at a company, and each manager's vote."""
        join, w, p = self._where(company=name, year=year)
        rows = self.db.execute(
            f"SELECT p.* FROM proposals p WHERE {w} "
            "ORDER BY p.meeting_date DESC, p.ballot_key, p.institution_id LIMIT ?",
            p + [limit]).fetchall()
        total = self.db.execute(f"SELECT COUNT(*) FROM proposals p WHERE {w}", p).fetchone()[0]
        return _env("company", {"name": name, "year": year},
                    {"matching": total, "shown": len(rows), "truncated": total > len(rows),
                     "proposals": [self._prop(r) for r in rows]},
                    self._matched("proposals", "p", join, w, p))

    def holdings(self, institution: str, company: str) -> dict:
        """The lines about a company in the 13-F reports on file, as they were filed. It does not say
        what the whole firm holds, and adds nothing up: options, bonds and shares are lines of their own."""
        iid = self._inst(institution)
        base = ("FROM holdings h JOIN filings f ON f.accession = h.accession "
                "WHERE f.institution_id = ? AND f.form_type LIKE '13F%'")
        held = [(r[0] or "", _issuer_code(r[1]), r[2]) for r in self.ledger.execute(
            f"SELECT h.issuer_name, h.cusip, COUNT(*) {base} GROUP BY 1, 2", (iid,))]
        sql, args = self._company_sql("h", company, held)
        rows = [dict(r) for r in self.ledger.execute(
            f"""SELECT f.form_type, f.cik AS filer_cik, f.period_of_report, h.issuer_name, h.cusip, h.title_class,
                       h.put_call, h.shares_type, SUM(h.shares) AS amount, SUM(h.value_usd) AS value_usd,
                       f.accession, f.source_url
                {base} AND {sql} GROUP BY f.accession, h.cusip, h.title_class, h.put_call, h.shares_type
                ORDER BY h.cusip = ? DESC, f.period_of_report DESC, value_usd DESC""",
            (iid, *args, company.strip().upper()))]
        from . import registry
        about = registry.load().get(iid) or {}
        wrong_unit = {r["accession"] for r in rows} & set(_thousands_filings(self.ledger)) if rows else set()
        for r in rows:
            if r["accession"] in wrong_unit:
                r["value_usd"] = None
        return _env("holdings", {"institution": iid, "company": company},
                    {"matching": len(rows), "lines": rows[:50]},
                    ["A 13-F is the report of one legal filer (`filer_cik`). A firm may file several and the record "
                     "may hold only a small one, so never write that the firm holds, bought or sold an amount.",
                     *([f"The register about this filer: {about.get('display_name')}. {about.get('notes') or ''}"]
                       if about else []),
                     *([f"Values of {', '.join(sorted(wrong_unit))} are left out: the filing states thousands."]
                       if wrong_unit else []),
                     "`amount` is what `title_class`, `shares_type` and `put_call` say it is: shares, the shares an "
                     "option refers to, or the face value of a note (PRN; some filers write SH for notes too). "
                     "Never add lines up. A put gains when the price falls.",
                     "An index fund holds a stock because the index does; a holding alone says nothing about the "
                     "manager's view.",
                     *([] if rows else ["Nothing found. The record holds few filings, mostly one quarter "
                                        "(see coverage()), so this is not evidence that nothing was held."])])

    # -- 6. checking
    def policy_pieces(self, commitment_id: int) -> list[str]:
        """The whole text of one version in order, its short pieces included. Item 2i + 1 is
        sentence i, item 2i whatever short text stands before it ("" if none)."""
        short = {r[0]: r[1] for r in self.db.execute(
            "SELECT before_seq, text FROM policy_fragments WHERE commitment_id=?", (commitment_id,))}
        out = []
        for seq, text in self.db.execute("SELECT seq, text FROM policy_sentences WHERE "
                                         "commitment_id=? ORDER BY seq", (commitment_id,)):
            out += [short.get(seq, ""), text]
        return [*out, short.get(len(out) // 2, "")]

    def verify_quote(self, commitment_id: int, text: str) -> dict:
        """Is this exact wording in that archived version? Whitespace and
        typographic quotes are normalised; nothing else is forgiven."""
        v = self.db.execute("SELECT * FROM policy_versions WHERE commitment_id=?",
                            (commitment_id,)).fetchone()
        if not v:
            raise ValueError(f"no policy version {commitment_id}")
        body = norm(" ".join(self.policy_pieces(commitment_id)))
        return _env("verify_quote", {"commitment_id": commitment_id, "text": text},
                    {"present": norm(text) in body, "version": dict(v)}, [])

    def sql(self, query: str, limit: int = 200) -> dict:
        """Read-only SQL over the engine index (tables: proposals,
        policy_versions, policy_sentences). For questions no tool covers."""
        if not query.lstrip().lower().startswith(("select", "with")):
            raise ValueError("read-only: SELECT / WITH only")
        deadline = time.monotonic() + SQL_SECONDS
        self.db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, SQL_MAX_BYTES)
        self.db.set_progress_handler(lambda: time.monotonic() > deadline, 100_000)
        try:
            rows = [dict(r) for r in self.db.execute(query).fetchmany(min(max(int(limit), 1), 1000))]
        except sqlite3.OperationalError as exc:
            raise ValueError(f"{exc} (a query may run {SQL_SECONDS} seconds)") from exc
        finally:
            self.db.set_progress_handler(None, 0)
        return _env("sql", {"query": query}, rows,
                    ["Hand-written SQL bypasses the tools' guards. `proposals` is already "
                     "one row per manager per proposal; do not re-weight by n_lines."])


CODING_SHIFT = "CODING SHIFT"          # prefix of the caveat desk.py looks for
_CODING_SHIFT_POINTS = 0.15
_CODING_MIN_ABSTAIN = 30

# Peers-type tools compare managers: a group with several advisers is several
# managers, so each adviser is its own entry (`t_rowe_price/TRPA`).
_ENTITY = ("CASE WHEN {0}.adviser IS NULL THEN {0}.institution_id "
           "ELSE {0}.institution_id || '/' || {0}.adviser END")
_ENTITY_NOTE = ["An entry written `institution/ADVISER` is one adviser of a group whose funds "
                "are voted by different advisers under different policies; advisers are "
                "compared separately, never pooled."]

# Tools that report votes (the desk requires `adviser` on a claim from one of
# these about a multi-adviser institution).
VOTE_TOOLS = ("proposals", "voting_record", "reversals", "say_vs_do", "director_record",
              "director_votes", "director_panel", "pay_record", "fund_split")

TOOLS = ("coverage", "policy_versions", "policy_counts", "policy_search", "policy_diff", "policy_in_force",
         "proposals", "voting_record", "peers", "ballot", "fund_votes", "fund_record", "fund_split", "reversals", "say_vs_do", "filers",
         "director_record", "director_votes", "director_peers", "director_panel", "pay_record",
         "company", "holdings", "verify_quote", "sql")


def proposal_key(r) -> tuple:
    """One real item, however many proposal ids it sits under: (CUSIP or issuer name,
    meeting date, normalised wording). Shared by `fund_record` and screen S5 so their
    counts agree."""
    return ((r["cusip"] or r["issuer_name"] or "").strip().upper(), r["meeting_date"],
            norm(r["description"]))


SHARE_CLASS_MIN_CUSIP = 8     # shorter codes (or none) identify no issuer: never collapsed


def share_class_key(r) -> tuple:
    """One BALLOT however many share classes it was filed under (common, preferreds: one
    proposal row per filed CUSIP): (institution, adviser, first 6 CUSIP characters, issuer
    name, meeting date, wording), all normalised. Legacy (line-weighted) rows never collapse. The issuer name is part of the key because
    non-US codes (Y1594G107 / Y1594G115) share a prefix without sharing an issuer. A row with
    no usable code, name, date or wording is its own ballot."""
    c = (r["cusip"] or "").strip().upper()
    iss, desc = norm(r["issuer_name"]), norm(r["description"])
    if (len(c) < SHARE_CLASS_MIN_CUSIP or not iss or not desc or not r["meeting_date"]
            or r["weight_basis"] == "lines"):      # 2022-23 legacy: items are told apart by
        return ("single", r["proposal_id"])        # printed number, which this table lacks
    return (r["institution_id"], r["adviser"], c[:6], iss, r["meeting_date"], desc)


_SUBTOPIC = (("lobby", re.compile(r"lobby", re.I)),
             ("political", re.compile(r"politic|contribution|expenditure|spending", re.I)))


def _subtopics(descs) -> frozenset:
    """Which sub-topic(s) of a lobbying/political-spend wording: 'lobbying' and 'political
    contributions' are separate proposals that often share a meeting."""
    return frozenset(n for n, rx in _SUBTOPIC for d in descs if rx.search(d or ""))


def link_wordings(ballots: list[dict]) -> list[tuple[str, str]]:
    """Pairs of ballot keys that word ONE shareholder proposal differently (an ISS short
    title vs the issuer's long title). Precision first: two wordings link only when they
    share issuer (CUSIP[:6] + normalised name), meeting date, theme tags and direction AND
    are the only two wordings for that meeting+theme (one-to-one; three or more = ambiguity,
    no link) AND no manager filed both (one that did proves two items). Wordings already
    joined by a share-class ballot count as one. Stored rows are never rewritten."""
    meetings: dict[tuple, list[dict]] = defaultdict(list)
    for b in ballots:
        r = b["row"]
        c = (r["cusip"] or "").strip().upper()
        iss = norm(r["issuer_name"])
        if len(c) < SHARE_CLASS_MIN_CUSIP or not iss or not r["meeting_date"] or not r["themes"]:
            continue
        meetings[(c[:6], iss, r["meeting_date"], r["themes"], r["oppositional"])].append(b)
    out = []
    for bs in meetings.values():
        groups: list[dict] = []                 # wordings, merged where a ballot joins keys
        for b in bs:
            keys = {m["ballot_key"] for m in b["rows"]}
            ents = {m["ent"] for m in b["rows"]}
            descs = {m["description"] for m in b["rows"]}
            hit = [g for g in groups if g["keys"] & keys]
            for g in hit:
                groups.remove(g)
            groups.append({"keys": keys.union(*(g["keys"] for g in hit)),
                           "ents": ents.union(*(g["ents"] for g in hit)),
                           "descs": descs.union(*(g["descs"] for g in hit))})
        if (len(groups) == 2 and not groups[0]["ents"] & groups[1]["ents"]
                and _subtopics(groups[0]["descs"]) == _subtopics(groups[1]["descs"])
                and (_ballot_tokens(" ".join(groups[0]["descs"]))
                     & _ballot_tokens(" ".join(groups[1]["descs"])))):
            out.append(tuple(sorted(min(g["keys"]) for g in groups)))
    return out


def ballot_linker(ballots: list[dict]):
    """`find(ballot_key) -> root key`: the ONE cross-manager matching rule. A ballot filed
    under several class keys matches another manager's ballot when ANY of its keys does
    (union-find over the keys of each collapsed ballot), and `link_wordings` joins one-to-one
    wording variants. Shared by `peers` and the screens so they count the same ballots; an
    unknown key is its own root."""
    parent: dict[str, str] = {}

    def find(k):
        if k not in parent:
            return k
        while parent[k] != k:
            parent[k] = parent[parent[k]]
            k = parent[k]
        return k
    for b in ballots:
        for m in b["rows"]:
            parent.setdefault(m["ballot_key"], m["ballot_key"])
    for b in ballots:
        ks = [find(m["ballot_key"]) for m in b["rows"]]
        for k in ks[1:]:
            parent[find(k)] = ks[0]
    for a, c in link_wordings(ballots):
        parent[find(c)] = find(a)
    return find


def collapse_ballots(rows, prefer: dict | None = None) -> list[dict]:
    """Proposal rows -> ballots, one per `share_class_key`. A ballot's `position` is the
    classes' common position, or MIXED when they differ (never resolved to one class);
    `mgmt_rec` likewise. `row` is the representative: the class whose ballot_key is shared
    by most entities (`prefer`: ballot_key -> count), then the lowest proposal id, so a
    class only some managers filed still matches across managers."""
    groups: dict[tuple, list] = {}
    for r in rows:
        groups.setdefault(share_class_key(r), []).append(r)
    out = []
    for members in groups.values():
        members.sort(key=lambda r: (-(prefer or {}).get(r["ballot_key"], 0), r["proposal_id"]))
        pos = {m["position"] for m in members}
        mg = {m["mgmt_rec"] for m in members} - {""} or {""}
        out.append({"row": members[0], "rows": members, "n_rows": len(members),
                    "position": pos.pop() if len(pos) == 1 else "MIXED",
                    "mgmt_rec": mg.pop() if len(mg) == 1 else "MIXED"})
    return out


def _collapse_note(n_rows: int, ballots: list[dict]) -> dict:
    return {"share_class_rows_collapsed": n_rows - len(ballots),
            "mixed": sum(1 for b in ballots if b["position"] == "MIXED")}


SHARE_CLASS_CAVEAT = ("One ballot item filed under several share classes (common and "
                      "preferred stock: one proposal row per CUSIP) counts ONCE, matched by "
                      "institution, adviser, first 6 CUSIP characters, issuer name, meeting "
                      "date and wording. `share_class_rows_collapsed` is how many extra "
                      "rows that removed. When the classes were voted differently the ballot "
                      "is MIXED: counted in `mixed`, in neither FOR nor AGAINST and not in "
                      "the support rate. proposals() and ballot() still list every row.")


def _series_position(lines) -> str:
    """One fund series' position on one item from its lines, by the engine's own rule
    (`position_from_shares`: weighted by shares, by lines where none were filed, the
    minority side needing 5% to make a SPLIT). FOR | AGAINST | SPLIT | OTHER; withhold
    counts as AGAINST."""
    f = a = 0
    sf = sa = 0.0
    b, sb = 0, 0.0
    for ln in lines:
        hv = vote_code(ln["how_voted"])
        sh = ln.get("shares") or 0.0
        if hv == "FOR":
            f, sf = f + 1, sf + sh
        elif hv in ("AGAINST", "WITHHOLD"):
            a, sa = a + 1, sa + sh
        elif hv == "ABSTAIN":
            b, sb = b + 1, sb + sh
    pos = (position_from_shares(sf, sa, sb) if sf + sa + sb > 0
           else position_from_shares(f, a, b))
    return pos if pos in ("FOR", "AGAINST", "SPLIT") else "OTHER"


# Who sits on the board is a new question every year, even under the same words.
_ELECTION = re.compile(r"\b(?:re-?)?(?:elect|appoint|recall|dismiss|discharge)(?:s|ed|ing|ion)?\b"
                       r"|\bremov\w+\b.{0,30}\bdirectors?\b|\bslate\b|\bnominees?\b"
                       r"|\bnumber\s+of\s+(?:directors|board|supervis)", re.IGNORECASE)


_FORMAL = {"amend", "approve", "adopt", "change", "changes", "articles", "association", "incorporation",
           "bylaws", "bylaw", "charter", "statutes", "constitution", "company", "companys", "boards",
           "board", "directors", "item", "vote", "resolution", "requested", "submitted", "shareholders",
           "other", "business", "certain", "provisions", "corporate", "general", "meeting", "agenda",
           "s", "regulations", "governing", "documents"}


def _names_a_subject(title: str | None) -> bool:
    """"Amend Articles of Association" or "Shareholder Proposal 1" can be any question."""
    return any(t.isalpha() and t not in _FORMAL for t in _ballot_tokens(title or ""))


def _same_subject(a, b) -> bool:
    """Do two proposals share a theme (or does neither have one)?"""
    ta, tb = ({t for t in r["themes"].split(",") if t} for r in (a, b))
    return bool(ta & tb) or not (ta or tb)


_LEGAL = {"the", "inc", "incorporated", "corp", "corporation", "co", "company", "companies", "plc",
          "ltd", "limited", "sa", "ag", "nv", "se", "ab", "asa", "spa", "llc", "lp"}


def _company_words(name: str | None) -> list[str]:
    """A company's name without apostrophes, punctuation and legal form: McDonald's
    Corporation -> mcdonalds."""
    t = unicodedata.normalize("NFKD", (name or "").casefold())       # Nestl\u00e9 = Nestle
    t = "".join(c for c in t if not unicodedata.combining(c) and c not in "'\u2019`")
    words = re.findall(r"[^\W_]+", t)
    return [w for w in words if w not in _LEGAL] or words


def _issuer_code(cusip: str | None) -> str:
    """The issuer part of a CUSIP (first six of nine): the same for all its share classes."""
    c = (cusip or "").strip().upper()
    return "" if not set(c) - set("0 -") else c[:6] if len(c) == 9 else c


def _find_company(wanted: str, known: list[tuple[str, str, int]]) -> tuple[set[str], set[str]]:
    """({names as filed}, {first six CUSIP characters}) of the ONE company `wanted` names.
    `known`: (name, cusip6, how many rows). A name that fits several companies is refused:
    "Toyota" is a car maker and a loom maker, and their votes must not be added up."""
    want = "".join(_company_words(wanted))
    if not want:
        raise ValueError("company is empty")
    code = wanted.strip().upper() if re.search(r"\d", wanted) else ""
    exact, within = [], []
    for name, c6, _n in known:
        ws = _company_words(name)
        if "".join(ws) == want or c6 and c6 in (code, code[:6]):
            exact.append((name, c6))
        elif any("".join(ws[i:j]) == want for i in range(len(ws)) for j in range(i + 1, len(ws) + 1)):
            within.append((name, c6))
    found = exact or within
    # One filing gave Linde the code of Swatch, and "Linde" answered with Swatch's votes: a code
    # that stands beside other names in most rows (four of five) is not this company's if it has
    # a code of its own. If it has none, it was renamed.
    names, weight = {n for n, _ in found}, defaultdict(lambda: [0, 0])
    for name, c6, n in known:
        weight[c6][name in names] += n
    share = {c6: w[1] / sum(w) for c6, w in weight.items() if c6 and w[1]}
    foreign = {c6 for c6, s in share.items() if s < 0.2 and c6 != code[:6]}
    if any(s > 0.5 for s in share.values()):
        found = [(n, c6) for n, c6 in found if c6 not in foreign]
    firms: list[tuple[set, set]] = []              # (keys, cusips), joined where they overlap
    for name, c6 in found:
        keys, codes = {"".join(_company_words(name))}, {c6} - {""}
        for other in [f for f in firms if f[0] & keys or f[1] & codes]:
            firms.remove(other)
            keys, codes = keys | other[0], codes | other[1]
        firms.append((keys, codes))
    if len(firms) > 1:
        names = sorted({n for n, _ in found})
        raise ValueError(f"{wanted!r} fits {len(firms)} companies: {'; '.join(names[:15])}"
                         f"{' ...' if len(names) > 15 else ''}. Give the full name or the CUSIP")
    codes = firms[0][1] if firms else set()
    return {n for n, _ in found}, codes


def _clean(**kw) -> dict:
    """Args as the caller gave them, minus the unset ones — so an envelope's
    `args` can be fed straight back to `call()` to reproduce the result."""
    return {k: v for k, v in kw.items() if v not in (None, False)}


def _env(tool: str, args: dict, result, caveats: list[str]) -> dict:
    return {"tool": tool, "args": args, "result": result, "caveats": caveats}


def call(tool: str, **kwargs) -> dict:
    """Dispatch by name — the one entry point the CLI, MCP server and the draft
    verifier all share, so a claim is checked by the same code that produced it."""
    if tool not in TOOLS:
        raise ValueError(f"unknown tool {tool!r}; tools: {', '.join(TOOLS)}")
    return getattr(Engine(), tool)(**kwargs)


def dumps(env: dict) -> str:
    return json.dumps(env, indent=1, default=str, ensure_ascii=False)
