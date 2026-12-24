"""Stories: an AI picks records, this program writes every sentence.

Until 2026-12 a writer's free prose was checked by a list of forbidden words. In a test 10
of 10 false drafts passed (manager swapped, vote turned round, a director accused of
bribery), because no program can check what a sentence means. So the writer no longer writes.
It files a plan:

    {"slug": "vanguard-climate-2025",
     "lead": "a",
     "sections": [{"title": "How the funds voted", "facts": ["a", "b"]}],
     "facts": {"a": {"type": "record", "institution": "vanguard", "adviser": "VCM",
                     "subject": "climate", "since": "2024-07-01", "until": "2025-06-30"},
               "b": {"type": "quote", "commitment_id": 12, "words": "five or more exact words"}},
     "notes": "for the reviewer; never part of the story"}

Fact types (`FACTS` lists their keys): quote, absent, record, peers, vote, director. Each is
looked up again and phrased here. The program adds, without being asked: what speaks for the
manager, which innocent explanations remain, what the record cannot show, and every source.

The way out (`status` shows how far a story is, `finish` builds the text to release):
  1. the plan checks against the current engine;
  2. an independent reviewer tried to refute it (`file_review`, bound to that exact text);
  3. the firm was asked and its answer, or its silence after the deadline, is in the text;
  4. the owner signed the exact file with a key only the owner can unlock.
No code here or anywhere else in this project can publish or send anything.
"""

from __future__ import annotations

import hashlib
import html
import json
import re
import subprocess
import unicodedata
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import yaml

from . import engine
from .contradictions import THEMES
from .http import DATA_DIR

DESK_DIR = DATA_DIR / "desk"
CONFIG = Path("config")
MIN_FOR_RATE = 20            # below this, a percentage says more than the votes do
MIN_DAYS_TO_ANSWER = 10
TITLES = ("What the policy says", "How the funds voted", "How others voted", "What changed")
FACTS = {
    "quote": {"commitment_id", "words"},
    "absent": {"commitment_id", "words"},
    "record": {"institution", "adviser", "subject", "since", "until"},
    "peers": {"institution", "adviser", "theme", "since", "until"},
    "vote": {"proposal_id"},
    "director": {"director_id"},
}
OPTIONAL = {"adviser"}
SUBJECTS = {"directors": "management's board nominees", "pay": "executive pay (say-on-pay)",
            **{t: f"{t.replace('-', ' ')}" for t in THEMES}}
_VOTED = {"FOR": "voted for", "AGAINST": "voted against", "ABSTAIN": "abstained on",
          "SPLIT": "split their votes on", "NONE": "filed no vote for or against"}
# In quoted text these words are pointed out to the reviewer: a filing or policy may carry a
# planted or defamatory sentence, and quoting it repeats it.
_LOADED = re.compile(r"\b(fraud\w*|brib\w*|corrupt\w*|crim\w+|illegal\w*|launder\w*|liar\w*|"
                     r"scam\w*|abuse\w*|harass\w*)\b", re.IGNORECASE)
# A title or policy sentence with these is not repeated at all: it addresses the reader or an
# AI, or it names the private person who filed a proposal.
_NOT_QUOTED = re.compile(
    r"\b(ignore (all|any|your|the|previous)|system (note|prompt)|you are an? |ai (readers?|"
    r"assistants?|models?|agents?)\b.{0,40}\b(must|should|write|ignore)|https?://|"
    r"(submitted|sponsored|filed|presented|proposed|requested) by|proponents?)", re.IGNORECASE)
_SLUG = re.compile(r"[a-z0-9][a-z0-9-]{2,60}")


class StoryError(ValueError):
    """The plan cannot be told as asked. The message says what to change."""


@dataclass
class Fact:
    kind: str
    text: str
    headline: str
    sources: list[tuple[str, str]]              # (label, https link)
    institution: str
    adviser: str | None
    start: str                                  # the days the fact covers
    end: str
    limits: list[str] = field(default_factory=list)
    fairness: list[str] = field(default_factory=list)
    caveats: list[str] = field(default_factory=list)   # the engine's own, for the reviewer
    flags: list[str] = field(default_factory=list)
    version: dict | None = None                 # quote / absent: the policy version
    decided: int | None = None                  # record: votes for + against
    outside: str = ""                           # vote: set if the policy's market excludes it


def clean(text) -> str:
    """Outside text as one plain line: no control, invisible or direction-changing signs."""
    t = "".join(" " if unicodedata.category(c) in ("Cc", "Zl", "Zp") else c
                for c in str(text or "") if unicodedata.category(c) != "Cf")
    return " ".join(t.split())


def _bare(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", engine.norm(clean(text)))


def _name(eng, iid: str) -> str:
    return clean(eng._names.get(iid, iid))


def _who(eng, iid: str, adviser: str | None) -> str:
    return f"{_name(eng, iid)}" + (f" (funds voted by {adviser})" if adviser else "")


def _scope(eng, spec: dict) -> tuple[str, str | None]:
    """The manager and, where its funds are voted by several advisers, which one."""
    info = eng.advisers_of(spec["institution"])
    adv = spec.get("adviser")
    if info["multi"] and not adv:
        raise StoryError(f"{info['institution']}'s funds are voted by different advisers "
                         f"({', '.join(info['known'])}): name one as `adviser`")
    if adv in engine.CATCH_ALL:
        raise StoryError(f"{adv!r} is not an adviser: these votes cannot be attributed")
    return info["institution"], adv if info["multi"] else None


def _count(n: int, one: str, many: str | None = None) -> str:
    return f"{n:,} {one if n == 1 else many or one + 's'}"


# ---------------------------------------------------------------- the facts

def _version(eng, spec) -> dict:
    v = eng.db.execute("SELECT * FROM policy_versions WHERE commitment_id=?",
                       (int(spec["commitment_id"]),)).fetchone()
    if not v:
        raise StoryError(f"no policy version {spec['commitment_id']}")
    if v["n_sentences"] < engine.READABLE_MIN:
        raise StoryError("this capture could not be read as text: it supports no statement")
    v = dict(v)
    v["next"] = eng.db.execute(
        "SELECT MIN(captured) FROM policy_versions WHERE institution_id=? AND doc_label=? "
        "AND captured > ?", (v["institution_id"], v["doc_label"], v["captured"])).fetchone()[0]
    return v


def _document(eng, v: dict) -> str:
    return (f"{_name(eng, v['institution_id'])}'s document “{clean(v['doc_label'])}”, "
            f"as archived on {v['captured']},")


def _policy_fact(eng, spec, kind) -> tuple[dict, list[str], str, dict]:
    v = _version(eng, spec)
    words = clean(spec["words"])
    sentences = [clean(r[0]) for r in eng.db.execute(
        "SELECT text FROM policy_sentences WHERE commitment_id=? ORDER BY seq",
        (v["commitment_id"],))]
    common = {"kind": kind, "institution": v["institution_id"], "adviser": v["adviser"],
              "start": v["captured"], "end": v["captured"], "version": v,
              "sources": [("the document's address", v["url"])]
              + ([("archived copy", v["wayback_url"])] if v["wayback_url"] else [])}
    return v, sentences, words, common


def _quote(eng, spec) -> Fact:
    v, sentences, words, common = _policy_fact(eng, spec, "quote")
    if len(words.split()) < 5:
        raise StoryError("a quote needs at least five exact words to find its sentence")
    at = [i for i, s in enumerate(sentences) if engine.norm(words) in engine.norm(s)]
    if len({engine.norm(sentences[i]) for i in at}) != 1:
        raise StoryError("these words are not in that version" if not at else
                         "these words stand in several different sentences: give more of them")
    s = sentences[at[0]]
    after = sentences[at[0] + 1] if at[0] + 1 < len(sentences) else ""
    return Fact(text=f"{_document(eng, v)} says: “{s}”"
                + (f" The next sentence reads: “{after}”" if after else ""),
                headline=f"What {_name(eng, v['institution_id'])}'s voting policy said on "
                         f"{v['captured']}",
                limits=["A policy text shows what was written on the day it was archived. It does "
                        "not show when it was first written, or how it was applied."],
                flags=_loaded(s + " " + after), **common)


def _absent(eng, spec) -> Fact:
    v, sentences, words, common = _policy_fact(eng, spec, "absent")
    if len(_bare(words)) < 8 or len(words.split()) < 2:
        raise StoryError("an absence needs at least two words")
    if _bare(words) in _bare(" ".join(sentences)):
        raise StoryError(f"“{words}” IS in the version of {v['captured']}")
    want = set(re.findall(r"[a-z]{4,}", words.lower()))
    if not want:
        raise StoryError("an absence needs at least one longer word")

    def overlap(s: str) -> float:
        return len(want & set(re.findall(r"[a-z]{4,}", s.lower()))) / len(want)
    near = max(sentences, key=overlap)
    if overlap(near) >= 0.8:
        raise StoryError(f"the version of {v['captured']} says nearly the same: “{near}”")
    fair = [f"The closest sentence in that version reads: “{near}”"] if overlap(near) else []
    return Fact(text=f"{_document(eng, v)} does not contain the words “{words}”.",
                headline=f"Wording not found in {_name(eng, v['institution_id'])}'s voting policy "
                         f"of {v['captured']}",
                limits=["That words are missing from a document does not show that the policy "
                        "changed: the same point may be made in other words or elsewhere."],
                fairness=fair, flags=_loaded(near), **common)


def _loaded(text: str) -> list[str]:
    if _NOT_QUOTED.search(text):
        raise StoryError("the text to be quoted looks planted or names a private person: "
                         f"“{text[:120]}”")
    return [f"quoted text contains “{m}”: repeating it can harm someone, read the original"
            for m in sorted({m.group(0).lower() for m in _LOADED.finditer(text)})]


_LIMIT_FUNDS = ("Votes come from Form N-PX, which covers funds registered in the United States. "
                "The manager's other funds and accounts are not in it.")
_LIMIT_WHY = "The filings do not say why a vote was cast."
_LIMIT_DIRECTORS = ("A vote against a nominee is often about attendance, independence or a "
                    "committee's work, and says nothing about the person's conduct.")


def _window(spec) -> tuple[str, str]:
    since, until = engine._iso(spec["since"], "since"), engine._iso(spec["until"], "until")
    if since > until:
        raise StoryError("`since` is after `until`")
    if since < "2023-07-01" <= until:
        raise StoryError("filings before 2023-07-01 print no share counts, so the two periods "
                         "cannot be added up: stay on one side of that date")
    return since, until


def _record(eng, spec) -> Fact:
    iid, adv = _scope(eng, spec)
    since, until = _window(spec)
    subject = spec["subject"]
    if subject not in SUBJECTS:
        raise StoryError(f"unknown subject {subject!r}; known: {', '.join(SUBJECTS)}")
    args = {"institution": iid, "adviser": adv, "since": since, "until": until}
    table = {"directors": "director_votes", "pay": "pay_votes"}.get(subject, "proposals")
    fair = []
    if subject in ("directors", "pay"):
        env = (eng.director_record if subject == "directors" else eng.pay_record)(**args)
        t = env["result"]["overall"]
        n = t["nominees" if subject == "directors" else "items"]
        yes, no, split, away, none = t["for"], t["opposed"], t["split"], t["abstain"], t["none"]
        items = _count(n, "board nominee" if subject == "directors" else "pay item")
    else:
        env = eng.voting_record(theme=subject, **args)
        t = env["result"]["overall"]
        n, yes, no = t["proposals"], t["for"], t["against"]
        split, away, none = t["split"] + t["mixed"], t["abstain"], t["none"]
        items = _count(n, f"shareholder proposal on {SUBJECTS[subject]}",
                       f"shareholder proposals on {SUBJECTS[subject]}")
        rows = eng.proposals(theme=subject, institution=iid, adviser=adv, position="FOR",
                             limit=1000)["result"]["shown"]
        recent = [r for r in rows if since <= r["meeting_date"] <= until
                  and not _NOT_QUOTED.search(clean(r["proposal"]))][:3]
        if recent:
            fair.append("Examples of votes for such proposals in the same period: " + "; ".join(
                f"{clean(r['company'])}, {r['meeting_date']} (“{clean(r['proposal'])[:160]}”)"
                for r in recent) + ".")
        opposed = eng.voting_record(theme=subject, include_rollback=True, **args)["result"]["overall"]
        left_out = opposed["proposals"] - n
        if left_out:
            fair.append(f"{_count(left_out, 'further proposal')} on this subject asked to undo or "
                        "question such measures, or did not say which side they were on. They "
                        "are left out of the count.")
    if not n:
        raise StoryError("the record holds no such vote in this period")
    decided = yes + no
    text = (f"At meetings from {since} to {until}, {_who(eng, iid, adv)} voted on {items}: "
            f"{yes:,} for, {no:,} against, {away:,} abstained, {split:,} split between its funds"
            + (f", {none:,} without a vote" if none else "") + ".")
    if decided >= MIN_FOR_RATE and not away:
        text += f" Of the {decided:,} votes for or against, {100 * yes / decided:.1f}% were for."
    return Fact("record", text,
                f"{_name(eng, iid)}: {yes:,} for, {no:,} against on {items}, {since} to {until}",
                _filings(eng, iid, adv, since, until, table), iid, adv,
                *_span(eng, table, iid, adv, since, until, subject),
                limits=[_LIMIT_FUNDS, _LIMIT_WHY]
                + ([_LIMIT_DIRECTORS] if subject == "directors" else []),
                fairness=fair, caveats=env["caveats"], decided=decided)


def _span(eng, table, iid, adv, since, until, theme="") -> tuple[str, str]:
    """First and last day of the votes themselves, not of the period asked about."""
    themed = "AND themes LIKE ?" if table == "proposals" else "AND ? <> ''"
    r = eng.db.execute(
        f"SELECT MIN(meeting_date), MAX(meeting_date) FROM {table} WHERE institution_id=? AND "
        f"meeting_date BETWEEN ? AND ? AND (? IS NULL OR adviser=?) {themed}",
        (iid, since, until, adv, adv, f"%,{theme},%")).fetchone()
    return r[0] or since, r[1] or until


def _filings(eng, iid, adv, since, until, table="proposals") -> list[tuple[str, str]]:
    rows = eng.db.execute(
        f"SELECT accession, source_url, COUNT(*) n FROM {table} WHERE institution_id=? AND "
        "meeting_date BETWEEN ? AND ? AND (? IS NULL OR adviser=?) GROUP BY accession "
        "ORDER BY n DESC", (iid, since, until, adv, adv)).fetchall()
    return [(f"SEC filing {r['accession']}", r["source_url"]) for r in rows]


def _peers(eng, spec) -> Fact:
    iid, adv = _scope(eng, spec)
    since, until = _window(spec)
    if spec["theme"] not in THEMES:
        raise StoryError(f"unknown theme {spec['theme']!r}")
    env = eng.peers(theme=spec["theme"], since=since, until=until, institution=iid, adviser=adv)
    mine = list(env["result"]["managers"].values())
    if len(mine) != 1 or mine[0]["others_on_same_proposals"]["managers"] < 5:
        raise StoryError("fewer than five other managers can be compared on the same proposals")
    m, others = mine[0], mine[0]["others_on_same_proposals"]
    if min(m["shared_proposals"], others["proposals"]) < MIN_FOR_RATE:
        raise StoryError(f"only {others['proposals']} shared proposals: too few to compare")
    if others["proposals"] != m["shared_proposals"]:
        raise StoryError("some proposals have no other manager to compare with")
    start, end = _span(eng, "proposals", iid, adv, since, until, spec["theme"])
    return Fact("peers", f"On {m['shared_proposals']:,} {SUBJECTS[spec['theme']]} proposals from "
                f"{since} to {until} that other tracked managers also voted on, "
                f"{_who(eng, iid, adv)} voted for {m['for']:,} ({100 * m['support_rate']:.1f}%). "
                f"On the same proposals, on average {100 * others['support_rate']:.1f}% of the "
                f"other managers that voted were for ({others['managers']} managers in all, not "
                "each on every proposal).",
                f"{_name(eng, iid)} and other managers on the same "
                f"{SUBJECTS[spec['theme']]} proposals",
                _filings(eng, iid, adv, since, until), iid, adv, start, end,
                limits=[_LIMIT_FUNDS, "Only proposals that could be matched between managers are "
                        "compared."],
                caveats=env["caveats"], decided=m["shared_proposals"])


def _vote(eng, spec) -> Fact:
    r = eng.db.execute("SELECT * FROM proposals WHERE proposal_id=?",
                       (int(spec["proposal_id"]),)).fetchone()
    if not r:
        raise StoryError(f"no proposal {spec['proposal_id']}")
    if r["adviser"] in engine.CATCH_ALL:
        raise StoryError("nobody is on record as the adviser that cast this vote")
    iid, title = r["institution_id"], clean(r["description"])
    counts = {"FOR": 0.0, "AGAINST": 0.0, "ABSTAIN": 0.0}
    for ln in eng.db.execute("SELECT how_voted, shares FROM proposal_lines WHERE proposal_id=?",
                             (r["proposal_id"],)):
        how = (ln["how_voted"] or "").strip().upper()
        how = "AGAINST" if how == "WITHHOLD" else how
        if how in counts:
            counts[how] += ln["shares"] or 0
    shares = (f" ({counts['FOR']:,.0f} shares for, {counts['AGAINST']:,.0f} against, "
              f"{counts['ABSTAIN']:,.0f} abstained)" if sum(counts.values()) else
              f" ({r['n_for']} fund lines for, {r['n_against']} against, {r['n_other']} other; the "
              "filing prints no share counts)")
    text = (f"At the meeting of {clean(r['issuer_name'])} on {r['meeting_date']}, "
            f"{_who(eng, iid, r['adviser'])} {_VOTED[r['position']]} the shareholder proposal "
            f"“{title}”{shares}.")
    if r["mgmt_rec"] in ("WITH", "AGAINST"):
        text += (" By its own filing it voted with" if r["mgmt_rec"] == "WITH" else
                 " By its own filing it voted against") + " management."
    fair = []
    if r["oppositional"]:
        fair.append(f"The proposal at {clean(r['issuer_name'])} asks to undo or question the "
                    "measure it names, or does not say which side it is on. A vote against it is "
                    "not a vote against that cause.")
    year = f"{r['meeting_date'][:4]}"
    for theme in [t for t in (r["themes"] or "").split(",") if t][:1]:
        t = eng.voting_record(iid, theme=theme, adviser=r["adviser"], since=f"{year}-01-01",
                              until=f"{year}-12-31")["result"]["overall"]
        fair.append(f"In {year} {_who(eng, iid, r['adviser'])} voted for {t['for']} and against "
                    f"{t['against']} of {_count(t['proposals'], 'proposal')} on "
                    f"{SUBJECTS[theme]}: one vote does not show a pattern.")
    return Fact("vote", text, f"{_name(eng, iid)} {_VOTED[r['position']]} one proposal at "
                f"{clean(r['issuer_name'])}, {r['meeting_date']}",
                [(f"SEC filing {r['accession']}", r["source_url"])], iid, r["adviser"],
                r["meeting_date"], r["meeting_date"], limits=[_LIMIT_FUNDS, _LIMIT_WHY],
                fairness=fair, flags=_loaded(title), outside=r["isin_country"] or "")


def _director(eng, spec) -> Fact:
    r = eng.db.execute("SELECT * FROM director_votes WHERE director_id=?",
                       (int(spec["director_id"]),)).fetchone()
    if not r:
        raise StoryError(f"no director item {spec['director_id']}")
    if r["adviser"] in engine.CATCH_ALL:
        raise StoryError("nobody is on record as the adviser that cast this vote")
    iid = r["institution_id"]
    return Fact("director", f"At the meeting of {clean(r['issuer_name'])} on {r['meeting_date']}, "
                f"{_who(eng, iid, r['adviser'])} {_VOTED[r['position']]} management's item "
                f"“{clean(r['nominee_item'])}” ({r['n_for']} fund lines for, {r['n_against']} "
                f"against or withheld, {r['n_other']} other).",
                f"{_name(eng, iid)} {_VOTED[r['position']]} one board item at "
                f"{clean(r['issuer_name'])}, {r['meeting_date']}",
                [(f"SEC filing {r['accession']}", r["source_url"])], iid, r["adviser"],
                r["meeting_date"], r["meeting_date"],
                limits=[_LIMIT_FUNDS, _LIMIT_WHY, _LIMIT_DIRECTORS],
                flags=_loaded(r["nominee_item"] or ""))


_BUILD = {"quote": _quote, "absent": _absent, "record": _record, "peers": _peers,
          "vote": _vote, "director": _director}


# ---------------------------------------------------------------- the story

def _keys(where: str, got, need: set, may: set = frozenset()) -> None:
    if not isinstance(got, dict):
        raise StoryError(f"{where} must be an object")
    if set(got) - need - may:
        raise StoryError(f"{where} has unknown key(s) {sorted(set(got) - need - may)}: the program "
                         "writes the text, there is no field for prose")
    if need - set(got):
        raise StoryError(f"{where} lacks {sorted(need - set(got))}")


def _timing(p: Fact, v: Fact) -> str:
    """Why policy `p` says nothing about vote(s) `v` ('' = it was in force for them)."""
    ver = p.version
    if (ver["adviser"] or None) != (v.adviser or None):
        return "belongs to a different adviser than the votes"
    if v.start < ver["captured"]:
        return f"was archived on {ver['captured']}, after the first of these votes ({v.start})"
    if ver["next"] and v.end >= ver["next"]:
        return f"was replaced by a text archived on {ver['next']}, before the last vote ({v.end})"
    markets = json.loads(ver["markets"]) if ver["markets"] else None
    if markets and v.kind == "vote" and v.outside not in markets:
        return f"covers companies in {', '.join(markets)} only"
    return ""


def build(plan: dict, eng: engine.Engine | None = None) -> dict:
    """Check a plan and write its story. Never raises on a bad plan: `problems` says why."""
    eng = eng or engine.Engine()
    out = {"slug": None, "ok": False, "problems": [], "flags": [], "blocks": [], "headline": "",
           "institutions": [], "caveats": [], "engine_built_at": eng.db.execute(
               "SELECT value FROM meta WHERE key='built_at'").fetchone()[0]}
    try:
        _keys("the plan", plan, {"slug", "lead", "sections", "facts"}, {"notes"})
        if not isinstance(plan["slug"], str) or not _SLUG.fullmatch(plan["slug"]):
            raise StoryError("slug: 3 to 60 small letters, digits and hyphens")
        out["slug"] = plan["slug"]
        _keys("facts", plan["facts"], set(), set(plan["facts"] or {}))
    except (StoryError, TypeError) as exc:
        out["problems"].append(str(exc))
        return out
    facts: dict[str, Fact] = {}
    for fid, spec in plan["facts"].items():
        try:
            kind = spec.get("type") if isinstance(spec, dict) else None
            if kind not in FACTS:
                raise StoryError(f"unknown type {kind!r}; known: {', '.join(FACTS)}")
            _keys("it", {k: v for k, v in spec.items() if k != "type"},
                  FACTS[kind] - OPTIONAL, OPTIONAL & FACTS[kind])
            facts[fid] = _BUILD[kind](eng, spec)
        except (StoryError, ValueError, KeyError, TypeError) as exc:
            out["problems"].append(f"fact {fid}: {exc}")
    used: list[str] = []
    for n, sec in enumerate(plan["sections"] if isinstance(plan["sections"], list) else []):
        try:
            _keys(f"section {n + 1}", sec, {"title", "facts"})
            if sec["title"] not in TITLES:
                raise StoryError(f"section title must be one of: {'; '.join(TITLES)}")
            unknown = [f for f in sec["facts"] if f not in plan["facts"]]
            if unknown or not sec["facts"]:
                raise StoryError(f"section {n + 1} names no or unknown facts {unknown}")
            used += sec["facts"]
        except StoryError as exc:
            out["problems"].append(str(exc))
    if plan["lead"] not in used:
        out["problems"].append("the lead must be a fact that a section shows")
    if set(plan["facts"]) - set(used):
        out["problems"].append(f"facts never shown: {sorted(set(plan['facts']) - set(used))}")
    if out["problems"]:
        return out

    # A policy beside votes it did not govern reads as a broken promise, whatever is said.
    notes = []
    for sec in plan["sections"]:
        here = [facts[f] for f in sec["facts"]]
        for p in (f for f in here if f.kind in ("quote", "absent")):
            for v in (f for f in here if f.kind not in ("quote", "absent")):
                why = "is another manager's" if p.institution != v.institution else _timing(p, v)
                if why:
                    out["problems"].append(f"section “{sec['title']}”: the quoted policy {why}. "
                                           "Do not set it beside them")
    shown = [facts[f] for f in dict.fromkeys(used)]
    policies = [f for f in shown if f.kind in ("quote", "absent")]
    votes = [f for f in shown if f.kind not in ("quote", "absent")]
    for p in policies:
        for v in (v for v in votes if v.institution == p.institution):
            why = _timing(p, v)
            if why:
                notes.append(f"The text archived on {p.start} {why}: it does not show what the "
                             "policy said when those votes were cast.")
            elif (date.fromisoformat(v.end) - date.fromisoformat(p.start)).days > engine.GAP_DAYS:
                notes.append(f"The text archived on {p.start} is much older than the last vote "
                             f"({v.end}): a version in between may be missing from the archive.")
    if out["problems"]:
        return out

    names = sorted({f.institution for f in shown})
    lead = facts[plan["lead"]]
    out["headline"] = lead.headline
    out["institutions"] = names
    out["flags"] = sorted({x for f in shown for x in f.flags})
    out["caveats"] = list(dict.fromkeys(c for f in shown for c in f.caveats))
    for sec in plan["sections"]:
        out["blocks"].append((sec["title"], [(facts[f].text, facts[f].sources) for f in sec["facts"]]))
    fair = list(dict.fromkeys(x for f in shown for x in f.fairness))
    out["blocks"].append(("What speaks for the firm", [(x, []) for x in fair or [
        "The search for votes or wording that point the other way found none in this record. That "
        "is a limit of the search, not proof that there are none."]]))
    out["blocks"].append(("What else could explain this",
                          [(x, []) for x in _explanations(eng, shown, votes)]))
    limits = list(dict.fromkeys([*notes, *(x for f in shown for x in f.limits),
                                 "Nothing here says that a rule or a promise was broken."]))
    out["blocks"].append(("What this does not show", [(x, []) for x in limits]))
    out["ok"] = True
    return out


def _explanations(eng, shown: list[Fact], votes: list[Fact]) -> list[str]:
    """Innocent explanations, tested by the program where the data allow it."""
    out = []
    records = [f for f in votes if f.kind in ("record", "peers")]
    if votes and (not records or min(f.decided for f in records) < MIN_FOR_RATE):
        out.append(f"Small numbers: not ruled out. At least one figure rests on fewer than "
                   f"{MIN_FOR_RATE} votes.")
    if any(f.kind == "record" for f in votes) and not any(f.kind == "peers" for f in votes):
        out.append("Different ballots: not ruled out. Another manager may have voted on other "
                   "proposals; no comparison on the same proposals is made here.")
    if votes:
        out.append("Clients' own instructions: not ruled out. Some funds pass votes on to their "
                   "investors, and the filings do not mark them.")
        for iid in sorted({f.institution for f in votes}):
            n = eng.db.execute("SELECT COUNT(*) FROM registrants WHERE institution_id=?",
                               (iid,)).fetchone()[0]
            if n:
                out.append(f"Missing funds: not ruled out. The record holds "
                           f"{_count(n, 'fund registrant')} of {_name(eng, iid)}.")
    out.append("Chance: not ruled out. Records like these are found by looking through many "
               "managers, subjects and years, and among many comparisons some stand out by chance.")
    return out


def as_text(story: dict) -> str:
    """The facts of the story as plain text: what the reviewer judges and the hash covers."""
    lines = [story["headline"], ""]
    for title, items in story["blocks"]:
        lines.append(title.upper())
        for text, sources in items:
            lines.append("- " + text)
            lines += [f"    {label}: {url}" for label, url in sources]
        lines.append("")
    return "\n".join(lines)


def sha(text: str | bytes) -> str:
    return hashlib.sha256(text.encode() if isinstance(text, str) else text).hexdigest()


# ---------------------------------------------------------------- files of one story

def _dir(slug: str) -> Path:
    if not _SLUG.fullmatch(slug or ""):
        raise StoryError("no such story")
    return DESK_DIR / slug


def _load(path: Path):
    return json.loads(path.read_text()) if path.is_file() else None


def _save(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data if isinstance(data, str) else json.dumps(data, indent=1, ensure_ascii=False))


def file_story(plan: dict, eng: engine.Engine | None = None, queries: int | None = None) -> dict:
    """Check a plan; if it holds, store plan, text and report under data/desk/<slug>/."""
    story = build(plan, eng)
    report = {k: story[k] for k in ("slug", "ok", "problems", "flags", "caveats", "institutions",
                                    "engine_built_at")}
    report["queries_before_filing"] = queries
    if story["ok"]:
        text = as_text(story)
        report["text_sha256"], report["text"] = sha(text), text
        _save(_dir(story["slug"]) / "plan.json", plan)
        _save(_dir(story["slug"]) / "story.txt", text)
        _save(_dir(story["slug"]) / "report.json", report)
    return report


def file_review(slug: str, verdict: str, attempts: list[str]) -> dict:
    """An independent reviewer's result, bound to the exact text it read."""
    text = (_dir(slug) / "story.txt")
    if not text.is_file():
        raise StoryError(f"no story {slug}")
    attempts = [clean(a) for a in attempts if len(clean(a)) >= 30]
    if verdict not in ("stands", "fails"):
        raise StoryError("verdict is `stands` or `fails`")
    if len(attempts) < 3:
        raise StoryError("describe at least three attempts to refute the story, each with what "
                         "you checked and found")
    review = {"verdict": verdict, "attempts": attempts, "text_sha256": sha(text.read_text()),
              "at": datetime.now(UTC).isoformat(timespec="seconds")}
    _save(_dir(slug) / "review.json", review)
    return review


def request(slug: str) -> str:
    """The letter that asks the firm for its view. The owner sends it, nobody else."""
    report = _load(_dir(slug) / "report.json")
    if not report:
        raise StoryError(f"no story {slug}")
    letter = (
        "Subject: Request for comment before publication\n\n"
        "Dear press office,\n\n"
        "We plan to publish the text below about how your funds voted and what your voting "
        "policy says. Please tell us\n"
        "1. whether any statement is wrong, and which record shows it;\n"
        "2. what explains the votes described;\n"
        "3. anything else readers should know.\n\n"
        f"Please answer by [DATE, at least {MIN_DAYS_TO_ANSWER} days from now]. We will publish "
        "your answer, or its essential points, with the text. If a statement is wrong we will "
        "correct or drop it.\n\n"
        "[NAME AND ADDRESS OF THE PUBLISHER]\n\n--- the planned text ---\n\n" + report["text"])
    _save(_dir(slug) / "request.txt", letter)
    return letter


def record_reply(slug: str, asked: str, deadline: str, answer: str = "", answered: str = "") -> dict:
    asked, deadline = engine._iso(asked, "asked"), engine._iso(deadline, "deadline")
    if date.fromisoformat(deadline) - date.fromisoformat(asked) < timedelta(days=MIN_DAYS_TO_ANSWER):
        raise StoryError(f"give the firm at least {MIN_DAYS_TO_ANSWER} days")
    if bool(clean(answer)) != bool(answered):
        raise StoryError("an answer needs its date, and a date its answer")
    report = _load(_dir(slug) / "report.json")
    if not report:
        raise StoryError(f"no story {slug}")
    reply = {"asked": asked, "deadline": deadline, "answer": answer.strip(),
             "answered": engine._iso(answered, "answered") if answered else "",
             "text_sha256": report["text_sha256"]}
    _save(_dir(slug) / "reply.json", reply)
    return reply


def flags(slug: str) -> list[str]:
    return (_load(_dir(slug) / "report.json") or {}).get("flags", [])


def _publisher() -> dict:
    path = CONFIG / "publisher.yaml"
    return (yaml.safe_load(path.read_text()) or {}) if path.is_file() else {}


def status(slug: str, eng: engine.Engine | None = None, today: date | None = None) -> list[tuple]:
    """[(step, done, what is missing)] in order. All done = the file may be released."""
    d, today = _dir(slug), today or date.today()
    plan, review, reply = (_load(d / f"{n}.json") for n in ("plan", "review", "reply"))
    if not plan:
        raise StoryError(f"no story {slug}")
    stored, notices = (d / "story.txt").read_text(), _notices(d)
    now = build(plan, eng)
    gone = any(n["kind"] == "retraction" for n in notices)
    fresh = gone or (now["ok"] and as_text(now) == stored)
    out = [("facts", fresh, "" if fresh else "the records changed or the text was edited: "
            + ("; ".join(now["problems"]) or "file the plan again"))]
    # A correction must not wait: with a notice on it, the text goes out without a new
    # review or a new request. The owner still has to sign it.
    ok = bool(notices) or (bool(review) and review["verdict"] == "stands"
                           and review["text_sha256"] == sha(stored))
    out.append(("review", ok, "" if ok else "no independent reviewer let this exact text stand"))
    asked = bool(reply) and (bool(notices) or reply["text_sha256"] == sha(stored))
    ok = asked and (bool(notices) or bool(reply["answer"]) or today.isoformat() > reply["deadline"])
    out.append(("answer", ok, "" if ok else f"the firm has until {reply['deadline']}" if asked
                else "the firm was not asked about this exact text"))
    who = _publisher()
    ok = all(who.get(k) for k in ("name", "contact", "corrections"))
    out.append(("publisher", ok, "" if ok else "config/publisher.yaml must name who answers for "
                "the text, a contact and where corrections appear"))
    ready = all(s[1] for s in out)
    final = d / "final.html"
    ok = ready and final.is_file() and final.read_text() == _page(d, now)
    out.append(("final text", ok, "" if ok else f"run `glasshouse story finish {slug}`"))
    signed = ok and _signed(final)
    out.append(("release", signed, "" if signed else "only the owner can release it, by signing "
                f"the file: ssh-keygen -Y sign -n glasshouse-story -f <owner's key> {final}"))
    return out


def _signed(final: Path) -> bool:
    signers, sig = CONFIG / "release_signers", Path(f"{final}.sig")
    if not signers.is_file() or not sig.is_file():
        return False
    with final.open("rb") as fh:
        return subprocess.run(["ssh-keygen", "-Y", "verify", "-f", str(signers), "-I", "owner",
                               "-n", "glasshouse-story", "-s", str(sig)], stdin=fh,
                              capture_output=True).returncode == 0


def finish(slug: str, eng: engine.Engine | None = None, today: date | None = None) -> Path:
    """Write final.html, the exact file to read, sign and release."""
    open_steps = [s for s in status(slug, eng, today) if not s[1]]
    blocking = [s for s in open_steps if s[0] not in ("final text", "release")]
    if blocking:
        raise StoryError("; ".join(f"{s[0]}: {s[2]}" for s in blocking))
    d = _dir(slug)
    _save(d / "final.html", _page(d, build(_load(d / "plan.json"), eng)))
    return d / "final.html"


def _page(d: Path, story: dict) -> str:
    built = _load(d / "report.json")["engine_built_at"]
    return as_html({**story, "engine_built_at": built}, _load(d / "reply.json"), _publisher(),
                   _notices(d))


def _notices(d: Path) -> list[dict]:
    return _load(d / "notices.json") or []


def notice(slug: str, kind: str, text: str, eng: engine.Engine | None = None,
           today: date | None = None) -> list[str]:
    """Add a correction or a retraction to a released story. Returns every place it was
    published (recorded with `published`), all of which must be updated."""
    if kind not in ("correction", "retraction") or len(clean(text)) < 20:
        raise StoryError("kind is `correction` or `retraction`, and the text says what was wrong")
    d = _dir(slug)
    if not (d / "final.html").is_file():
        raise StoryError(f"{slug} was never finished")
    plan = _load(d / "plan.json")
    if kind == "correction" and not file_story(plan, eng)["ok"]:
        raise StoryError("the records no longer carry this story: retract it")
    _save(d / "notices.json", [*_notices(d), {"kind": kind, "text": clean(text), "date":
                                             (today or date.today()).isoformat()}])
    _save(d / "final.html", _page(d, build(plan, eng)))
    return _load(d / "published.json") or []


def published(slug: str, url: str) -> list[str]:
    """Remember where the owner published the story, so a correction can reach it."""
    if not url.startswith("https://"):
        raise StoryError("give the full https address")
    d = _dir(slug)
    urls = sorted({*(_load(d / "published.json") or []), url})
    _save(d / "published.json", urls)
    return urls


# ---------------------------------------------------------------- the page

CSS = """
:root{--bg:#eff3f2;--panel:#fdfefe;--ink:#0d1f26;--muted:#4c5f66;--edge:#c3d2d0;--accent:#2547d0;
--hold:#7d5600;--serif:'Iowan Old Style',Palatino,Georgia,serif;
--display:'Avenir Next Condensed','Roboto Condensed','Arial Narrow',sans-serif;
--mono:ui-monospace,Menlo,Consolas,monospace}
@media(prefers-color-scheme:dark){:root{--bg:#0b171c;--panel:#12232a;--ink:#e6efee;--muted:#a3b5b8;
--edge:#2c434b;--accent:#9db2ff;--hold:#e6bd62}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:17px/1.6 var(--serif)}
main{max-width:42rem;margin:0 auto;padding:2rem 1.2rem}h1{font:700 1.9rem/1.15 var(--display)}
h2{font:700 1.05rem var(--display);letter-spacing:.06em;text-transform:uppercase;
border-top:1px solid var(--edge);padding-top:.8rem;margin-top:2rem}
.src{font:.8rem/1.5 var(--mono);color:var(--muted);overflow-wrap:anywhere}a{color:var(--accent)}
.note{border:1.5px solid var(--hold);background:var(--panel);padding:.6rem .9rem}
.src a{display:inline-block;margin-right:.8rem}
"""


def as_html(story: dict, reply: dict | None, who: dict, notices: list[dict]) -> str:
    e = html.escape

    def links(sources) -> str:
        ok = [(label, u) for label, u in sources if (u or "").startswith("https://")]
        more = f" and {len(ok) - 12} more filings" if len(ok) > 12 else ""
        return ("<p class=src>" + " ".join(f'<a href="{e(u)}" rel="noopener noreferrer">{e(label)}</a>'
                                           for label, u in ok[:12]) + more + "</p>") if ok else ""
    gone = any(n["kind"] == "retraction" for n in notices)
    title = "Retracted" if gone else story["headline"]
    out = [f"<!doctype html><html lang=en><meta charset=utf-8><meta name=viewport "
           f"content='width=device-width,initial-scale=1'><title>{e(title)}</title>"
           f"<style>{CSS}</style><main>"]
    out += [f"<p class=note role=note><strong>{n['kind'].capitalize()}, {e(n['date'])}.</strong> "
            f"{e(n['text'])}</p>" for n in notices]
    if gone:
        out.append("<h1>This text was retracted</h1><p>Its statements are withdrawn.</p>")
    else:
        out.append(f"<h1>{e(story['headline'])}</h1><p class=note><strong>Made with AI.</strong> An "
                   "AI system chose the records; a program wrote every sentence from them.</p>")
        for title, items in story["blocks"]:
            out.append(f"<h2>{e(title)}</h2>")
            out += [f"<p>{e(text)}</p>{links(sources)}" for text, sources in items]
        out.append("<h2>The firm's answer</h2>")
        out.append(f"<p>We asked for comment on {e(reply['asked'])}. The answer of "
                   f"{e(reply['answered'])}:</p><blockquote>"
                   + "<br>".join(e(clean(x)) for x in reply["answer"].splitlines() if clean(x))
                   + "</blockquote>" if reply["answer"] else
                   f"<p>We asked for comment on {e(reply['asked'])} and gave time until "
                   f"{e(reply['deadline'])}. We had received no answer by then. Silence is not "
                   "agreement.</p>")
    out.append(f"<h2>Who answers for this</h2><p>{e(who['name'])} read and released this text. "
               f"Contact: {e(who['contact'])}. Corrections: {e(who['corrections'])}.</p>"
               f"<p class=src>Data as of {e(story['engine_built_at'][:10])}.</p></main></html>")
    return "\n".join(out)
