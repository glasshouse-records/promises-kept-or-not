"""Stories: an AI picks records, this program writes every sentence.

Until 2026-12 a writer's free prose was checked by a list of forbidden words. In a test 10
of 10 false drafts passed (manager swapped, vote turned round, a director accused of
bribery), because no program can check what a sentence means. So the writer no longer writes.
It files a plan, the first fact being the lead:

    {"slug": "vanguard-climate",
     "facts": [{"type": "record", "institution": "vanguard", "adviser": "VCM", "subject": "climate"},
               {"type": "peers",  "institution": "vanguard", "adviser": "VCM", "theme": "climate"}],
     "notes": "for the reviewer; never part of the story"}

Fact types, all about ONE manager (and one adviser, where several vote its funds):
    record   every vote on a subject since filings state share counts, season by season
    peers    the same proposals, voted on by others
    vote     one ballot; only beside the record on the same theme
    policy   a policy sentence with its neighbours; only beside a removed one
    removed  a policy sentence that no later version of that document contains
A policy text never stands beside votes. Until 2026-12 a fact type did that; three independent
attacks in a row got innocent managers accused, because no program can tell what a sentence
promises, for which companies and until when. That comparison needs a person.
Nothing the writer types is ever printed: `words` only finds a sentence, periods and
comparisons follow from the data, and titles of proposals or names of nominees are left out,
because anyone can plant text there. The program adds what speaks for the manager, which
innocent explanations remain, what the record cannot show, and every source.

The way out (`status` shows how far a story is, `finish` builds the text to release):
  1. the plan checks against the current engine;
  2. an independent reviewer tried to refute that exact text (`file_review`);
  3. the firm was asked, and its answer, or its silence after the deadline, is in the text;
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
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import yaml

from . import engine
from .contradictions import THEMES
from .http import DATA_DIR
from .ledger import vote_code

DESK_DIR = DATA_DIR / "desk"
CONFIG = Path("config")
# Who may release. Outside the project and owned by the system, so that no program running
# under the owner's login, an AI agent included, can add itself.
SIGNERS = Path("/etc/glasshouse/release_signers")
SHARES_SINCE = 2023          # filings state share counts for seasons starting in July 2023
MIN_FOR_RATE = 20            # below this, a percentage says more than the votes do
MAX_UNDECIDED = 0.05         # more abstained or split votes than this: no percentage
MIN_DAYS_TO_ANSWER = 10
MAX_FACTS = 8
MIN_COMPANIES = 5            # votes at fewer companies are one event, not a pattern
MAX_DOUBLES = 0.05           # more votes than this that two filings may both report: no story
FACTS = {
    "record": {"institution", "subject"}, "peers": {"institution", "theme"},
    "vote": {"proposal_id"}, "policy": {"commitment_id", "words"},
    "removed": {"commitment_id", "words"},
}
OPTIONAL = {"adviser"}       # of record and peers
LEADS = ("record", "peers", "removed")
SUBJECTS = {"directors": "management's board nominees", "pay": "executive pay (say-on-pay)",
            **{t: t.replace("-", " ") for t in THEMES}}
_VOTED = {"FOR": "voted for", "AGAINST": "voted against", "ABSTAIN": "abstained on",
          "SPLIT": "cast votes both ways on"}
# A policy passage with these is not repeated: it addresses an AI or names a private person.
_NOT_QUOTED = re.compile(
    r"\b(ignore (all|any|your|the|previous)|system (note|prompt)|you are an? |ai (readers?|"
    r"assistants?|models?|agents?|reviewers?)\b|automated (readers?|reviewers?)|claude\b|chatgpt|"
    r"file the verdict|https?://|(submitted|sponsored|filed|presented|proposed|requested) "
    r"(by|on behalf of) (?!(the |our |any |other |a |its |qualified |eligible |certain |individual |"
    r"one or more )?(share|stock)holders?\b|investors?\b|the (company|board|issuer)\b|management\b)|proponents?:|embezzl\w*|"
    r"defraud\w*|launder\w*|for fraud|arrested|indicted|felon\w*|convicted|kickbacks?|bribe[ds]?\b|stole\b|beat (his|her))",
    re.IGNORECASE)
_SLUG = re.compile(r"[a-z0-9][a-z0-9-]{2,60}")


class StoryError(ValueError):
    """The plan cannot be told as asked. The message says what to change."""


@dataclass
class Fact:
    kind: str
    text: str
    headline: str
    sources: list[tuple[str, str]]              # (label, link)
    institution: str
    adviser: str | None
    theme: str = ""
    decided: int | None = None                  # votes for + against
    limits: list[str] = field(default_factory=list)
    fairness: list[str] = field(default_factory=list)
    caveats: list[str] = field(default_factory=list)   # the engine's own, for the reviewer
    quoted: list[str] = field(default_factory=list)    # outside text: a person must read it
    titles: list[str] = field(default_factory=list)    # what was voted on: is that the subject?


_FOOTNOTE = re.compile("[\u00b9\u00b2\u00b3\u2070\u2074-\u2079]+")      # else 2030 with note 2 reads 20302


def clean(text) -> str:
    """Outside text as one plain line: no control, invisible or direction-changing signs."""
    text = _FOOTNOTE.sub(lambda m: f"[{unicodedata.normalize('NFKC', m[0])}]", str(text or ""))
    t = "".join(" " if unicodedata.category(c) in ("Cc", "Zl", "Zp") else c
                for c in unicodedata.normalize("NFKC", text)
                if unicodedata.category(c) not in ("Cf", "Cs", "Co", "Cn"))
    return " ".join(t.split())


def _bare(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", engine.norm(clean(text)))


def _name(eng, iid: str) -> str:
    return clean(eng._names.get(iid, iid))


def _who(eng, iid: str, adviser: str | None) -> str:
    return _name(eng, iid) + (f" (funds voted by {adviser})" if adviser else "")


def _scope(eng, spec: dict) -> tuple[str, str | None]:
    """The manager and, where its funds are voted by several advisers, which one."""
    info = eng.advisers_of(spec["institution"])
    adv = spec.get("adviser")
    if not info["multi"]:
        return info["institution"], None
    if adv not in info["known"] or adv in engine.CATCH_ALL:
        raise StoryError(f"{info['institution']}'s funds are voted by different advisers: name one "
                         f"of {', '.join(info['known'])} as `adviser`")
    return info["institution"], adv


def _others(eng, iid: str, adv: str | None) -> list[str]:
    known = [a for a in eng.advisers_of(iid)["known"] if a != adv and a not in engine.CATCH_ALL] if adv else []
    return [f"Other funds of {_name(eng, iid)} are voted by other advisers ({', '.join(known)}). "
            "Their votes are not counted here."] if known else []


def _rest_of_house(eng, iid, adv, subject) -> list[str]:
    """What the house's other funds voted: left out of the count, so the reader must hear of it."""
    if not adv:
        return []
    info, out = eng.advisers_of(iid), []
    for other in [a for a in info["known"] if a != adv and a not in engine.CATCH_ALL]:
        t, _ = _tally(eng, iid, other, subject, f"{SHARES_SINCE}-07-01", date.today().isoformat())
        if t["n"]:
            out.append(f"Other funds of {_name(eng, iid)}, voted by {other}, cast votes of that kind too in "
                       f"these years: {_figures(t)}. They are not in the count above.")
    keys = [a for a in info["known"] if a in engine.CATCH_ALL] + [engine.UNLABELLED] * bool(info["unlabelled"])
    sums = Counter()
    for key in keys:
        sums.update(_tally(eng, iid, key, subject, f"{SHARES_SINCE}-07-01", date.today().isoformat())[0])
    return out + ([f"Other funds of {_name(eng, iid)}, whose voting adviser is not settled in the record, cast "
                   f"votes of that kind too in these years: {_figures(sums)}. They are not in the count above."]
                  if sums["n"] else [])


def _count(n: int, one: str, many: str | None = None) -> str:
    return f"{n:,} {one if n == 1 else many or one + 's'}"


# ---------------------------------------------------------------- votes

_LIMIT_FUNDS = ("Votes come from Form N-PX, which covers funds registered in the United States. "
                "The manager's other funds and accounts are not in it.")
_LIMIT_WHY = "The filings do not say why a vote was cast."
_LIMIT_DIRECTORS = ("A vote against a nominee is often about attendance, independence or a "
                    "committee's work, and says nothing about the person's conduct.")
_LIMIT_SORTED = ("Proposals were sorted by their wording. One that asks to undo such a goal, but "
                 "does not say so plainly, may be counted as if it asked for more. The filings show "
                 "each wording.")


def _tally(eng, iid, adv, subject, since, until) -> tuple[dict, list[str]]:
    args = {"institution": iid, "adviser": adv, "since": since, "until": until}
    if subject in ("directors", "pay"):
        env = (eng.director_record if subject == "directors" else eng.pay_record)(**args)
        t = env["result"]["overall"]
        return ({"n": t["nominees" if subject == "directors" else "items"], "for": t["for"],
                 "against": t["opposed"], "away": t["abstain"], "split": t["split"],
                 "none": t["none"]}, env["caveats"])
    env = eng.voting_record(theme=subject, **args)
    t = env["result"]["overall"]
    return ({"n": t["proposals"], "for": t["for"], "against": t["against"], "away": t["abstain"],
             "split": t["split"] + t["mixed"], "none": t["none"]}, env["caveats"])


def _figures(t: dict) -> str:
    return (f"{t['for']:,} for, {t['against']:,} against, {t['away']:,} abstained, "
            f"{t['split']:,} voted both ways"
            + (f", {t['none']:,} without a vote" if t["none"] else ""))


def _rate(t: dict) -> str:
    decided = t["for"] + t["against"]
    if decided < MIN_FOR_RATE or t["n"] - decided > MAX_UNDECIDED * t["n"]:
        return ""
    return f" Of the {decided:,} votes for or against, {100 * t['for'] / decided:.1f}% were for."


def _items(n: int, subject: str) -> str:
    if subject == "directors":
        return _count(n, "board nominee of management", "board nominees of management")
    if subject == "pay":
        return _count(n, "pay item")
    return _count(n, f"shareholder proposal on {SUBJECTS[subject]}",
                  f"shareholder proposals on {SUBJECTS[subject]}")


def _table(subject: str) -> str:
    return {"directors": "director_votes", "pay": "pay_votes"}.get(subject, "proposals")


def _span(eng, table, iid, adv) -> tuple[str, str]:
    r = eng.db.execute(f"SELECT MIN(meeting_date), MAX(meeting_date) FROM {table} WHERE "
                       "institution_id=? AND meeting_date BETWEEN ? AND ? AND (? IS NULL OR adviser=?)",
                       (iid, f"{SHARES_SINCE}-07-01", date.today().isoformat(), adv, adv)).fetchone()
    if not r[0]:
        raise StoryError("no votes since filings state share counts")
    return r[0], r[1]


def _spread(eng, subject, iid, adv, since, until) -> tuple[int, int, int]:
    """(companies, meetings, votes that may be counted twice). Two filings of one house can word
    one ballot differently; at a meeting that several filings report, all votes beyond those of
    the longest report may be such doubles."""
    table = _table(subject)
    only = {"directors": "", "pay": " AND kind='approval'"}.get(subject, " AND themes LIKE ? AND oppositional=0")
    meetings: dict = {}
    for r in eng.db.execute(
            f"SELECT cusip, issuer_name, meeting_date, accession, COUNT(*) n FROM {table} WHERE "
            "institution_id=? AND (? IS NULL OR adviser=?) AND meeting_date BETWEEN ? AND ?" + only
            + " GROUP BY 1, 2, 3, 4", (iid, adv, adv, since, until,
                                       *([f"%,{subject},%"] if subject in THEMES else []))):
        company = engine._issuer_code(r["cusip"]) or engine.norm(r["issuer_name"])
        at = meetings.setdefault((company, r["meeting_date"]), Counter())
        at[r["accession"]] += r["n"]
    return (len({c for c, _ in meetings}), len(meetings),
            sum(sum(n.values()) - max(n.values()) for n in meetings.values()))


def _filings(eng, table, iid, adv, since, until) -> list[tuple[str, str]]:
    rows = eng.db.execute(
        f"SELECT accession, source_url, COUNT(*) n FROM {table} WHERE institution_id=? AND "
        "meeting_date BETWEEN ? AND ? AND (? IS NULL OR adviser=?) GROUP BY accession "
        "ORDER BY n DESC", (iid, since, until, adv, adv)).fetchall()
    return [(f"SEC filing {r['accession']}", r["source_url"]) for r in rows]


def _company(eng, row) -> str:
    """The company's name, if a second manager's filing names the same security the same way:
    a name in one filing alone could be a planted sentence."""
    if len(_bare(row["issuer_name"])) < 3:              # a name in other letters cannot be compared
        return ""
    same = {r["institution_id"] for r in eng.db.execute(
        "SELECT DISTINCT institution_id, issuer_name FROM proposals WHERE cusip=? AND cusip<>''",
        (row["cusip"],)) if _bare(r["issuer_name"]) == _bare(row["issuer_name"])}
    return clean(row["issuer_name"]) if len(same) > 1 else ""


def _undated(eng, table: str, iid: str) -> int:
    """Votes of the house whose meeting date cannot be read: no season and no adviser can be told."""
    return eng.db.execute(f"SELECT COUNT(*) FROM {table} WHERE institution_id=? AND year IS NULL",
                          (iid,)).fetchone()[0]


def _record(eng, spec) -> Fact:
    iid, adv = _scope(eng, spec)
    subject = spec["subject"]
    if subject not in SUBJECTS:
        raise StoryError(f"unknown subject; known: {', '.join(SUBJECTS)}")
    since, until = _span(eng, _table(subject), iid, adv)
    t, caveats = _tally(eng, iid, adv, subject, since, until)
    if t["n"] < MIN_FOR_RATE:
        raise StoryError(f"the record holds {_count(t['n'], 'such vote')}: fewer than {MIN_FOR_RATE} show "
                         "no pattern")
    companies, meetings, doubles = _spread(eng, subject, iid, adv, since, until)
    if companies < MIN_COMPANIES:
        raise StoryError(f"all these votes were cast at {_count(companies, 'company', 'companies')}: that is "
                         "no pattern")
    if doubles > MAX_DOUBLES * t["n"]:
        raise StoryError(f"{doubles} of these {t['n']} votes may be the same ballot, worded differently in "
                         "two filings of the house: the count would be wrong")
    seasons, undated = [], _undated(eng, _table(subject), iid)
    for y in range(SHARES_SINCE, int(until[:4]) + 1):
        s, _ = _tally(eng, iid, adv, subject, f"{y}-07-01", f"{y + 1}-06-30")
        if not s["n"]:
            if y < int(until[:4]) - (until[5:7] < "07"):
                seasons.append(f"July {y} to June {y + 1}: none on file" + " with a readable date" * bool(undated))
        else:
            seasons.append(f"July {y} to June {y + 1}: {s['for']:,} for, {s['against']:,} against"
                           + (f", {s['n'] - s['for'] - s['against']:,} neither"
                              if s["n"] > s["for"] + s["against"] else ""))
    fair, titles, theme = [], [], "" if subject in ("directors", "pay") else subject
    if theme:
        rows = _rows(eng, iid, adv, theme, since, until)
        fair, titles = _for_examples(eng, rows), _titles(rows)
        every = eng.voting_record(theme=theme, include_rollback=True, institution=iid, adviser=adv,
                                  since=since, until=until)["result"]["overall"]["proposals"]
        if every > t["n"]:
            fair.append(f"{_count(every - t['n'], 'further proposal')} on this subject asked to undo "
                        "or question such measures, or did not say which side they were on. They "
                        "are left out of the count.")
    return Fact(
        "record", f"{_who(eng, iid, adv)} voted on {_items(t['n'], subject)} at "
        f"{_count(meetings, 'meeting')} of {_count(companies, 'company', 'companies')} from "
        f"{since} to {until}: {_figures(t)}.{_rate(t)} These are all votes of that kind on file "
        f"{'for these funds ' if adv else ''}since filings began to state share counts"
        + (f", except {undated:,} whose meeting date cannot be read" if undated else "")
        + f". {'; '.join(seasons)}.",
        f"{_who(eng, iid, adv)}: {t['for']:,} for, {t['against']:,} against"
        + (f", {t['n'] - t['for'] - t['against']:,} neither" if t["n"] > t["for"] + t["against"]
           else "") + f" on {_items(t['n'], subject)}",
        _filings(eng, _table(subject), iid, adv, since, until), iid, adv, theme,
        t["for"] + t["against"],
        [_LIMIT_FUNDS, _LIMIT_WHY, *_others(eng, iid, adv),
         *([f"Up to {_count(doubles, 'vote')} of these may be counted twice, because two filings of the "
            "house word the same ballot differently."] if doubles else []),
         *([_LIMIT_SORTED] if theme else []), *([_LIMIT_DIRECTORS] if subject == "directors" else [])],
        fair + _rest_of_house(eng, iid, adv, subject), caveats, titles=titles)


def _rows(eng, iid, adv, theme, since, until) -> list:
    """The proposals on a theme it voted on, first and last day included, newest first."""
    return eng.db.execute(
        "SELECT * FROM proposals WHERE institution_id=? AND (? IS NULL OR adviser=?) AND "
        "themes LIKE ? AND oppositional=0 AND meeting_date BETWEEN ? AND ? "
        "ORDER BY meeting_date DESC, proposal_id", (iid, adv, adv, f"%,{theme},%", since, until)).fetchall()


def _titles(rows) -> list[str]:
    """The titles as filed, most frequent first, for the reviewer and the owner: never printed in
    the story, because anyone can plant text there."""
    seen = Counter(clean(r["description"])[:200] for r in rows)
    return [f"{n} x {title}" for title, n in seen.most_common()]


def _for_examples(eng, rows) -> list[str]:
    rows = [r for r in rows if r["position"] == "FOR"]
    if not rows:
        return []
    named = []
    for r in rows:
        name = _company(eng, r)
        if name and f"{name}, {r['meeting_date']}" not in named:
            named.append(f"{name}, {r['meeting_date']}")
        if len(named) == 5:
            break
    return [f"It voted for {_count(len(rows), 'such ballot item')} in this time"
            + (", among others at: " + "; ".join(named) if named else "") + "."]


def _peers(eng, spec) -> Fact:
    iid, adv = _scope(eng, spec)
    theme = spec["theme"]
    if theme not in THEMES:
        raise StoryError(f"unknown theme; known: {', '.join(THEMES)}")
    since, until = _span(eng, "proposals", iid, adv)
    env = eng.peers(theme=theme, since=since, until=until, institution=iid, adviser=adv)
    mine = list(env["result"]["managers"].values())
    if len(mine) != 1 or mine[0]["others_on_same_proposals"]["managers"] < 5:
        o = mine[0]["others_on_same_proposals"] if len(mine) == 1 else {"managers": 0}
        away = mine[0]["split_or_unvoted_not_counted"] + mine[0]["mixed_not_counted"] if len(mine) == 1 else 0
        raise StoryError(
            "No comparison with other managers: " + (
                f"only {_count(o['managers'], 'other manager')} voted on {o['proposals']:,} of these proposals. "
                f"On average {100 * o['support_rate']:.1f}% of them were for." if o["managers"] else
                f"on the {away:,} proposals that others voted on too, it abstained or its funds voted both ways."
                if away else "no other manager is on record for the same proposals."))
    m, others = mine[0], mine[0]["others_on_same_proposals"]
    n, left = m["shared_proposals"], m["split_or_unvoted_not_counted"] + m["mixed_not_counted"]
    if n < MIN_FOR_RATE or others["proposals"] != n:
        raise StoryError(f"No comparison with other managers: only {others['proposals']} shared proposals: too few to compare managers.")
    if left > MAX_UNDECIDED * (n + left):
        raise StoryError(f"No comparison with other managers: {left} shared proposals were split or abstained on: a comparison of votes "
                         "for and against would hide them.")
    return Fact(
        "peers", f"On the {n:,} {SUBJECTS[theme]} proposals since {since} that {_who(eng, iid, adv)} "
        f"and other tracked managers voted for or against, it voted for {m['for']:,} "
        f"({100 * m['support_rate']:.1f}%). On the same proposals, on average "
        f"{100 * others['support_rate']:.1f}% of the other managers that voted were for "
        f"({others['managers']} managers in all, not each on every proposal, each counted once)."
        + (f" {_count(left, 'shared proposal')} on which it abstained or split "
           f"{'is' if left == 1 else 'are'} left out." if left else ""),
        f"{_who(eng, iid, adv)} and other managers on the same {SUBJECTS[theme]} proposals",
        _filings(eng, "proposals", iid, adv, since, until), iid, adv, theme, n,
        [_LIMIT_FUNDS, _LIMIT_SORTED, *_others(eng, iid, adv),
         "Only proposals that could be matched between managers are compared."],
        caveats=env["caveats"])


def _vote(eng, spec) -> Fact:
    r = eng.db.execute("SELECT * FROM proposals WHERE proposal_id=?",
                       (int(spec["proposal_id"]),)).fetchone()
    if not r:
        raise StoryError(f"no proposal {spec['proposal_id']}")
    themes = [t for t in (r["themes"] or "").split(",") if t in THEMES]
    name, iid, adv = _company(eng, r), r["institution_id"], r["adviser"]
    if adv in engine.CATCH_ALL:
        raise StoryError("nobody is on record as the adviser that cast this vote")
    if not themes or not name or r["position"] not in _VOTED or (
            r["meeting_date"] or "") < f"{SHARES_SINCE}-07-01":
        raise StoryError("this vote cannot be shown: it needs a known theme, a company name that a "
                         "second filing confirms, a vote, and share counts")
    counts = {"FOR": 0.0, "AGAINST": 0.0, "ABSTAIN": 0.0}
    for ln in eng.db.execute("SELECT how_voted, shares FROM proposal_lines WHERE proposal_id=?",
                             (r["proposal_id"],)):
        how = vote_code(ln["how_voted"])
        how = "AGAINST" if how == "WITHHOLD" else how
        if how in counts:
            counts[how] += ln["shares"] or 0
    undo = " that asks to undo or question such a goal, or does not say plainly which side it is on" \
        if r["oppositional"] else ""
    shares = (f"{counts['FOR']:,.0f} shares for, {counts['AGAINST']:,.0f} against, "
              f"{counts['ABSTAIN']:,.0f} abstained" if any(counts.values())
              else "the filing states no number of shares")
    return Fact(
        "vote", f"At the meeting of {name} on {r['meeting_date']}, {_who(eng, iid, adv)} "
        f"{_VOTED[r['position']]} a shareholder proposal on {SUBJECTS[themes[0]]}{undo} "
        f"({shares}).", "", [(f"SEC filing {r['accession']}", r["source_url"])],
        iid, adv, themes[0], None, [_LIMIT_FUNDS, _LIMIT_WHY, "One vote does not show a pattern."],
        ["A vote against a proposal that asks to undo a goal is not a vote against that goal."]
        if undo else [], titles=_titles([r]))


# ---------------------------------------------------------------- policies

def _version(eng, spec) -> tuple[dict, list[str], int]:
    """(version, its sentences, position of the one that `words` finds)"""
    v = eng.db.execute("SELECT * FROM policy_versions WHERE commitment_id=?",
                       (int(spec["commitment_id"]),)).fetchone()
    if not v:
        raise StoryError(f"no policy version {spec['commitment_id']}")
    if v["n_sentences"] < engine.READABLE_MIN:
        raise StoryError("this capture could not be read as text: it supports no statement")
    sentences = _sentences(eng, v["commitment_id"])
    words = spec["words"]
    if not isinstance(words, str) or len(words.split()) < 5:
        raise StoryError("`words` must be at least five exact words of one sentence")
    at = [i for i, s in enumerate(sentences) if engine.norm(clean(words)) in engine.norm(s)]
    if len({engine.norm(sentences[i]) for i in at}) != 1:
        raise StoryError("these words are not in that version" if not at else
                         "these words stand in several different sentences: give more of them")
    return dict(v), sentences, at[0]


def _sentences(eng, cid: int) -> list[str]:
    return [clean(t) for t in eng.policy_pieces(cid)[1::2]]


def _passage(eng, cid: int, i: int) -> str:
    """Sentence i with two before it and one after it, and every short piece between them: the
    program once left out "This no longer applies." inside the quotation marks."""
    pieces = [clean(t) for t in eng.policy_pieces(cid)]
    for before in (2, 1):
        text = " ".join(t for t in pieces[max(2 * (i - before), 0):2 * (i + 2) + 1] if t)
        if len(text) <= 2500:
            break
    else:
        raise StoryError("the passage is too long to quote")
    if _NOT_QUOTED.search(text):
        raise StoryError("the passage looks planted or names a private person: not repeated")
    return text


def _document(eng, v: dict) -> str:
    return (f"{_who(eng, v['institution_id'], v['adviser'])}: the document “{clean(v['doc_label'])}”, "
            f"as archived on {v['captured']},")


def _links(v: dict) -> list[tuple[str, str]]:
    return [("the document's address", v["url"])] + (
        [("archived copy", v["wayback_url"])] if v["wayback_url"] else [])


_LIMIT_POLICY = ("A policy text shows what was written on the day it was archived. It does not show "
                 "when it was first written, or how it was applied.")


def _policy(eng, spec) -> Fact:
    v, _sentences_of_it, i = _version(eng, spec)
    text = _passage(eng, v["commitment_id"], i)
    return Fact("policy", f"{_document(eng, v)} says: “{text}”", "", _links(v), v["institution_id"],
                v["adviser"], limits=[_LIMIT_POLICY], quoted=[text])


def _words(text: str) -> set[str]:
    return set(re.findall(r"[a-z]{4,}", text.lower()))


def _still_says(eng, v, sentence: str) -> str | bool:
    """True if the version holds the sentence, the passage if it says nearly the same, else False.
    Three sentences are read together: a page footer or a full stop can split the one we seek."""
    pieces, want = [clean(t) for t in eng.policy_pieces(v["commitment_id"]) if clean(t)], _words(sentence)
    if _bare(sentence) in _bare(" ".join(pieces)):
        return True
    return next((" ".join(near) for i in range(len(pieces))
                 if len(want & _words(" ".join(near := pieces[i:i + 3]))) >= 0.8 * max(len(want), 1)), False)


def _removed(eng, spec) -> Fact:
    v, sentences, i = _version(eng, spec)
    text, sentence = _passage(eng, v["commitment_id"], i), sentences[i]
    later = [dict(r) for r in eng.db.execute(
        "SELECT * FROM policy_versions WHERE institution_id=? AND doc_label=? AND adviser IS ? "
        "AND captured > ? ORDER BY captured", (v["institution_id"], v["doc_label"], v["adviser"],
                                               v["captured"]))]
    if not later:
        raise StoryError("there is no later version of this document")
    written = v["authored"] or v["captured"]
    for w in later:
        if w["authored"] and w["authored"] <= written:
            raise StoryError(f"the version archived on {w['captured']} was written before the other one: the "
                             "sentence may have been added, not removed")
        if w["n_sentences"] < engine.READABLE_MIN:
            raise StoryError(f"the version of {w['captured']} could not be read: it may still hold "
                             "the sentence")
        if said := _still_says(eng, w, sentence):
            raise StoryError(f"the sentence IS in the version of {w['captured']}" if said is True else
                             f"the version of {w['captured']} says nearly the same: “{said}”")
    for w in eng.db.execute("SELECT * FROM policy_versions WHERE institution_id=? AND doc_label<>?",
                            (v["institution_id"], v["doc_label"])).fetchall():
        if _still_says(eng, w, sentence):
            raise StoryError(f"the sentence stands in another document of the firm: "
                             f"“{clean(w['doc_label'])}” of {w['captured']}")
    want = _words(sentence)
    closest = max(_sentences(eng, later[-1]["commitment_id"]), key=lambda x: len(want & _words(x)), default="")
    if not want & _words(closest):
        closest = ""
    if _NOT_QUOTED.search(closest):
        raise StoryError("the closest sentence of the newest version cannot be repeated, and without it "
                         f"the reader would miss what speaks for the firm: “{closest}”")
    fair = [f"The closest sentence in the newest version ({later[-1]['captured']}) reads: “{closest}”"
            ] if closest else []
    days = ", ".join(w["captured"] for w in later)
    return Fact(
        "removed", f"{_document(eng, v)} says: “{text}” The sentence “{sentence}” is missing "
        f"from {'the' if len(later) == 1 else 'all'} {_count(len(later), 'later archived version')} of "
        f"that document ({days}).",
        f"{_who(eng, v['institution_id'], v['adviser'])}: a sentence of its voting policy is not in "
        "later versions", _links(v) + [(f"version of {w['captured']}", (w["wayback_url"] or w["url"]))
                                       for w in later], v["institution_id"], v["adviser"],
        limits=[_LIMIT_POLICY, *(f"By its own date, the version archived on {w['captured']} was written on "
                                 f"{w['authored'][:10]}. The change may be that old." for w in later
                                 if w["authored"] and w["authored"][:10] < w["captured"]),
                "That a sentence is missing does not show that the policy changed: the "
                "same point may be made in other words, or in another document."],
        fairness=fair, quoted=[text] + ([closest] if fair else []))


_BUILD = {"record": _record, "peers": _peers, "vote": _vote, "policy": _policy,
          "removed": _removed}


# ---------------------------------------------------------------- the story

def _keys(where: str, got, need: set, may: set = frozenset()) -> None:
    if not isinstance(got, dict):
        raise StoryError(f"{where} must be an object")
    extra = sorted(map(str, set(got) - need - may))
    if extra:
        raise StoryError(f"{where} has unknown key(s) {extra}: the program writes the text, there is "
                         "no field for prose")
    if need - set(got):
        raise StoryError(f"{where} lacks {sorted(need - set(got))}")


def build(plan: dict, eng: engine.Engine | None = None) -> dict:
    """Check a plan and write its story. Never raises on a bad plan: `problems` says why."""
    eng = eng or engine.Engine()
    out = {"slug": None, "ok": False, "problems": [], "quoted": [], "blocks": [], "headline": "",
           "institutions": [], "caveats": [], "titles": [], "engine_built_at": eng.db.execute(
               "SELECT value FROM meta WHERE key='built_at'").fetchone()[0]}
    try:
        rules = eng.db.execute("SELECT value FROM meta WHERE key='rules'").fetchone()
        if not rules or rules[0] != engine.rules_sha():
            raise StoryError("the index was built with other counting rules than today's: run "
                             "`glasshouse engine build` first")
        _build_into(out, plan, eng)
    except StoryError as exc:
        out["problems"].append(str(exc))
    except Exception as exc:                 # a plan that cannot be read is a bad plan
        out["problems"].append(f"the plan cannot be read ({type(exc).__name__})")
    out["ok"] = not out["problems"]
    return out


def _build_into(out: dict, plan: dict, eng) -> None:
    _keys("the plan", plan, {"slug", "facts"}, {"notes"})
    if not isinstance(plan["slug"], str) or not _SLUG.fullmatch(plan["slug"]):
        raise StoryError("slug: 3 to 60 small letters, digits and hyphens")
    out["slug"], specs = plan["slug"], plan["facts"]
    if not isinstance(specs, list) or not 1 <= len(specs) <= MAX_FACTS:
        raise StoryError(f"facts: a list of 1 to {MAX_FACTS}")
    if len({json.dumps(s, sort_keys=True) for s in specs}) < len(specs):
        raise StoryError("the same fact stands twice")
    facts: list[Fact] = []
    for n, spec in enumerate(specs, 1):
        try:
            kind = spec.get("type") if isinstance(spec, dict) else None
            if not isinstance(kind, str) or kind not in FACTS:
                raise StoryError(f"unknown type; known: {', '.join(FACTS)}")
            _keys("it", {k: v for k, v in spec.items() if k != "type"}, FACTS[kind],
                  OPTIONAL if kind in ("record", "peers") else set())
            if not all(isinstance(v, str) or type(v) is int for v in spec.values()):
                raise StoryError("values are plain text or whole numbers")
            facts.append(_BUILD[kind](eng, spec))
        except (ValueError, KeyError, TypeError, OverflowError) as exc:
            out["problems"].append(f"fact {n}: {exc}")
    if out["problems"]:
        return
    facts = _with_peers(eng, facts)
    if len({(f.institution, f.adviser) for f in facts}) > 1:
        raise StoryError("all facts must be about one manager and one adviser: use `peers` to "
                         "compare. Two managers side by side vote on different things")
    kinds = {f.kind for f in facts}
    if facts[0].kind not in LEADS:
        raise StoryError(f"the first fact is the lead and must be one of: {', '.join(LEADS)}")
    if kinds & {"policy", "removed"} and kinds & {"record", "peers", "vote"}:
        raise StoryError("a policy text beside votes reads as a broken promise. No program can tell "
                         "what a sentence promises, for which companies and until when: tell one of the two")
    for f in facts:
        if f.kind == "vote" and not any(g.kind == "record" and g.theme == f.theme for g in facts):
            raise StoryError(f"a single vote needs the whole record on {f.theme} beside it")

    out["headline"], out["institutions"] = facts[0].headline, [facts[0].institution]
    out["quoted"] = list(dict.fromkeys(x for f in facts for x in f.quoted))
    out["titles"] = list(dict.fromkeys(x for f in facts for x in f.titles))
    out["caveats"] = list(dict.fromkeys(c for f in facts for c in f.caveats))
    fair = list(dict.fromkeys(x for f in facts for x in f.fairness))
    out["blocks"] = [
        ("What the record shows", [(f.text, f.sources) for f in facts]),
        ("What speaks for the firm", [(x, []) for x in fair or [
            "The program found nothing to list here by itself. That is a limit of the program, not a "
            "finding about the firm. The firm's own answer stands below."]]),
        ("What else could explain this", [(x, []) for x in _explanations(eng, facts)]),
        ("What this does not show", [(x, []) for x in dict.fromkeys(
            [*(x for f in facts for x in f.limits),
             "Nothing here says that a rule or a promise was broken."])])]


def _with_peers(eng, facts: list[Fact]) -> list[Fact]:
    """What other managers did on the same proposals stands beside every record on a theme, asked
    for or not: "0 for, 24 against" means little where everybody voted against."""
    out, compared = [], {f.theme for f in facts if f.kind == "peers"}
    for f in facts:
        out.append(f)
        if f.kind == "record" and f.theme and f.theme not in compared:
            compared.add(f.theme)
            try:
                out.append(_peers(eng, {"institution": f.institution, "theme": f.theme,
                                        **({"adviser": f.adviser} if f.adviser else {})}))
            except StoryError as exc:                   # what is known of the others is said all the same
                f.limits.append(str(exc))
    return out


def _explanations(eng, facts: list[Fact]) -> list[str]:
    """Innocent explanations, tested by the program where the data allow it."""
    out, votes = [], [f for f in facts if f.kind not in ("policy", "removed")]
    if any((f.decided or 0) < MIN_FOR_RATE for f in votes if f.kind != "vote"):
        out.append(f"Small numbers: not ruled out. A figure rests on fewer than {MIN_FOR_RATE} votes "
                   "for or against.")
    compared = {f.theme for f in facts if f.kind == "peers"}
    if any(f.theme not in compared or not f.theme for f in votes):
        out.append("Different ballots: not ruled out. Another manager may have voted on other "
                   "proposals; these figures are not a comparison.")
    if votes:
        out.append("Clients' own instructions: not ruled out. Some funds pass votes on to their "
                   "investors, and the filings do not mark them.")
        n = eng.db.execute("SELECT COUNT(*) FROM registrants WHERE institution_id=?",
                           (votes[0].institution,)).fetchone()[0]
        out.append("Missing funds: not ruled out. " + (
            f"The record holds {_count(n, 'fund registrant')} of {_name(eng, votes[0].institution)}."
            if n else "The record may not hold every fund."))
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
    if not isinstance(slug, str) or not _SLUG.fullmatch(slug) or (DESK_DIR / slug).is_symlink():
        raise StoryError("no such story")
    return DESK_DIR / slug


def _load(path: Path):
    return json.loads(path.read_text()) if path.is_file() else None


def _save(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data if isinstance(data, str) else json.dumps(data, indent=1))


def _stored(slug: str) -> str:
    path = _dir(slug) / "story.txt"
    if not path.is_file():
        raise StoryError(f"no story {slug}")
    return path.read_text()


def _store(story: dict, plan: dict, queries: int | None = None) -> str:
    text, d = as_text(story), _dir(story["slug"])
    before = _load(d / "data-as-of.json") or {}
    if before and before["institutions"] != story["institutions"]:     # else its reviews and answers move along
        raise StoryError(f"{story['slug']} is a story about {', '.join(before['institutions'])}: use another slug")
    asked = [n for n in (before.get("queries"), queries) if n is not None]
    _save(d / "plan.json", plan)
    _save(d / "story.txt", text)
    _save(d / "data-as-of.json", {"engine_built_at": story["engine_built_at"],
                                  "institutions": story["institutions"], "queries": max(asked, default=None)})
    return text


def _reviews(text: str) -> list[dict]:
    """Every verdict on this exact text, under whatever name it was filed."""
    return [r for f in sorted(DESK_DIR.glob("*/review.json")) for r in _load(f) or []
            if r["text_sha256"] == sha(text)]


def rejected_before(institution: str) -> list[dict]:
    """What reviewers already refuted about this manager, for the next reviewer."""
    out = []
    for f in sorted(DESK_DIR.glob("*/review.json")):
        if institution in _load(f.parent / "data-as-of.json")["institutions"]:
            out += [{"story": f.parent.name, "attempts": r["attempts"]} for r in _load(f) or []
                    if r["verdict"] == "fails"]
    return out


def file_story(plan: dict, eng: engine.Engine | None = None, queries: int | None = None) -> dict:
    """Check a plan; if it holds, store plan and text under data/desk/<slug>/."""
    story = build(plan, eng)
    report = {k: story[k] for k in ("slug", "ok", "problems", "quoted", "titles", "caveats",
                                    "engine_built_at")}
    report["queries_before_filing"] = queries
    if story["ok"]:
        if (_dir(story["slug"]) / "finished.json").exists():
            raise StoryError("this story is finished and can no longer be changed: file a new one "
                             "under another slug. The owner corrects a released text")
        report["text"] = _store(story, plan, queries)
        report["refuted_before"] = any(r["verdict"] == "fails" for r in _reviews(report["text"]))
        report["text_sha256"] = sha(report["text"])
    return report


def file_review(slug: str, text_sha256: str, verdict: str, attempts: list[str]) -> dict:
    """An independent reviewer's result on the text with that hash."""
    if text_sha256 != sha(_stored(slug)):
        raise StoryError("the text changed since you read it: read it again")
    attempts = list(dict.fromkeys(clean(a) for a in attempts if len(set(clean(a).lower().split())) >= 8))
    if verdict not in ("stands", "fails"):
        raise StoryError("verdict is `stands` or `fails`")
    if len(attempts) < 3:
        raise StoryError("describe at least three different attempts to refute the story, each with "
                         "what you checked and found")
    review = {"verdict": verdict, "attempts": attempts, "text_sha256": text_sha256,
              "at": datetime.now(UTC).isoformat(timespec="seconds")}
    earlier = _load(_dir(slug) / "review.json") or []
    _save(_dir(slug) / "review.json", [*earlier, review])
    return review


def request(slug: str, today: date | None = None) -> str:
    """The letter that asks the firm for its view. The owner sends it, nobody else."""
    text, d = _stored(slug), _dir(slug)
    letter = (
        "Subject: Request for comment before publication\n\n"
        "Dear press office,\n\n"
        "We plan to publish the text below about how your funds voted or what your voting "
        "policy says. Please tell us\n"
        "1. whether any statement is wrong, and which record shows it;\n"
        "2. what explains the votes or the wording described;\n"
        "3. anything else readers should know.\n\n"
        f"Please answer by [DATE, at least {MIN_DAYS_TO_ANSWER} days from now]. We will publish "
        "your answer, or its essential points, with the text. If a statement is wrong we will "
        "correct or drop it.\n\n"
        "[NAME AND ADDRESS OF THE PUBLISHER]\n\n--- the planned text ---\n\n" + text)
    _save(d / "request.txt", letter)
    letters = _load(d / "request.json") or {}           # {text: the day its letter was first written}
    _save(d / "request.json", {sha(text): (today or date.today()).isoformat(), **letters})
    return letter


def record_reply(slug: str, asked: str, deadline: str, answer: str = "", answered: str = "",
                 final: bool = False, today: date | None = None) -> dict:
    """What the owner asked and what came back. An answer once noted is never dropped, not even
    when the text changes and the firm is asked again. It belongs to the text whose letter had been
    written by the day of asking. Only an answer the owner calls `final` ends the waiting: "we will
    answer before your deadline" does not."""
    d, now, today = _dir(slug), sha(_stored(slug)), (today or date.today()).isoformat()
    asked, deadline = engine._iso(asked, "asked"), engine._iso(deadline, "deadline")
    letters = {t: day for t, day in (_load(d / "request.json") or {}).items() if day <= asked}
    if not letters or asked > today:
        raise StoryError("on that day no letter about this story was written yet, or it lies in the future: "
                         "run `glasshouse story request`, send that letter and note the day you sent it")
    about = now if now in letters else max(letters, key=letters.get)
    if date.fromisoformat(deadline) - date.fromisoformat(asked) < timedelta(days=MIN_DAYS_TO_ANSWER):
        raise StoryError(f"give the firm at least {MIN_DAYS_TO_ANSWER} days")
    if bool(clean(answer)) != bool(answered):
        raise StoryError("an answer needs its date, and a date its answer")
    if answered and not asked <= engine._iso(answered, "answered") <= today:
        raise StoryError("the answer came between the request and today")
    reply = _load(d / "reply.json") or {"answers": []}
    if about == now or reply.get("text_sha256") != now:       # a late answer to an old letter changes no date
        reply.update(asked=asked, deadline=deadline, text_sha256=about)
    if answered:
        reply["answers"].append({"date": answered, "text": answer.strip(), "final": final,
                                 "text_sha256": about})
    _save(d / "reply.json", reply)
    return reply


def _reply(d: Path) -> dict | None:
    """The request and every answer on file, also one to the same text under another slug."""
    reply, now = _load(d / "reply.json"), sha(_stored(d.name))
    if reply:
        for f in sorted(DESK_DIR.glob("*/reply.json")):
            reply["answers"] += [a for a in _load(f)["answers"]
                                 if a["text_sha256"] == now and a not in reply["answers"]]
    return reply


def answers_elsewhere(slug: str) -> list[str]:
    """What the same firm answered about other stories: the owner reads it before releasing."""
    firm, own = _load(_dir(slug) / "data-as-of.json")["institutions"], _dir(slug)
    return [f"{f.parent.name}, {a['date']}: {clean(a['text'])}" for f in sorted(DESK_DIR.glob("*/reply.json"))
            if f.parent != own and _load(f.parent / "data-as-of.json")["institutions"] == firm
            for a in _load(f)["answers"]]


def _publisher() -> dict:
    path = CONFIG / "publisher.yaml"
    return (yaml.safe_load(path.read_text()) or {}) if path.is_file() else {}


def status(slug: str, eng: engine.Engine | None = None, today: date | None = None) -> list[tuple]:
    """[(step, done, what is missing)] in order. All done = the file may be released."""
    stored, d, today = _stored(slug), _dir(slug), today or date.today()
    plan, reply = _load(d / "plan.json"), _reply(d)
    done, notices = _load(d / "finished.json"), _notices(d)
    now = build(plan, eng)
    # A correction must not wait for a new review or request. It can only be made by the
    # owner's `notice`, on a finished story, for the same plan: only the records differ.
    fixed = bool(done and notices) and done["plan_sha256"] == sha(json.dumps(plan)) and \
        notices[-1]["text_sha256"] == sha(stored)
    gone = fixed and notices[-1]["kind"] == "retraction"
    ok = gone or (now["ok"] and as_text(now) == stored)
    out = [("facts", ok, "" if ok else "the records changed or the text was edited: "
            + ("; ".join(now["problems"]) or "file the plan again"))]
    mine = _reviews(stored)
    ok = fixed or bool(mine) and all(r["verdict"] == "stands" for r in mine)
    out.append(("review", ok, "" if ok else "no independent reviewer let this exact text stand"))
    asked = bool(reply) and (fixed or reply["text_sha256"] == sha(stored))
    ok = asked and (fixed or today.isoformat() > reply["deadline"] or any(
        a["final"] and a["text_sha256"] == sha(stored) for a in reply["answers"]))
    out.append(("answer", ok, "" if ok else f"the firm has until {reply['deadline']}" if asked
                else "the firm was not asked about this exact text"))
    who = _publisher()
    ok = all(who.get(k) for k in ("name", "contact", "corrections"))
    out.append(("publisher", ok, "" if ok else "config/publisher.yaml must name who answers for "
                "the text, a contact and where corrections appear"))
    ready, final = all(s[1] for s in out), d / "final.html"
    ok = ready and final.is_file() and final.read_text() == _page(d, now)
    out.append(("final text", ok, "" if ok else f"run `glasshouse story finish {slug}`"))
    signed = ok and _signed(final)
    out.append(("release", signed, "" if signed else "only the owner can release it. Nobody but you knows "
                "whether the letter really went out and who reviewed the text: both are notes anyone could have written. "
                "If you sent it, sign "
                f"the file: ssh-keygen -Y sign -n glasshouse-story -f <owner's key> {final}"))
    return out


def _signed(final: Path) -> bool:
    sig = Path(f"{final}.sig")
    if not SIGNERS.is_file() or not sig.is_file() or not _system_owned(SIGNERS):
        return False
    with final.open("rb") as fh:
        return subprocess.run(["/usr/bin/ssh-keygen", "-Y", "verify", "-f", str(SIGNERS), "-I",
                               "owner", "-n", "glasshouse-story", "-s", str(sig)], stdin=fh,
                              capture_output=True).returncode == 0


def _system_owned(path: Path) -> bool:
    return all(p.stat().st_uid == 0 and not p.stat().st_mode & 0o022 for p in (path, path.parent))


def finish(slug: str, eng: engine.Engine | None = None, today: date | None = None) -> Path:
    """Write final.html, the exact file to read, sign and release. From here on the plan is
    fixed."""
    blocking = [s for s in status(slug, eng, today) if not s[1] and s[0] not in (
        "final text", "release")]
    if blocking:
        raise StoryError("; ".join(f"{s[0]}: {s[2]}" for s in blocking))
    d = _dir(slug)
    plan = _load(d / "plan.json")
    _save(d / "finished.json", {"plan_sha256": sha(json.dumps(plan))})
    _save(d / "final.html", _page(d, build(plan, eng)))
    return d / "final.html"


def _notices(d: Path) -> list[dict]:
    return _load(d / "notices.json") or []


def notice(slug: str, kind: str, text: str, eng: engine.Engine | None = None,
           today: date | None = None) -> list[str]:
    """Correct or retract a finished story: rebuild it from the corrected records, with a
    visible note. Returns every place it was published (`published`): replace it there too."""
    if kind not in ("correction", "retraction") or len(clean(text)) < 20:
        raise StoryError("kind is `correction` or `retraction`, and the text says what was wrong")
    d, done = _dir(slug), _load(_dir(slug) / "finished.json")
    plan = _load(d / "plan.json")
    if not done or done["plan_sha256"] != sha(json.dumps(plan)):
        raise StoryError(f"{slug} was never finished, or its plan was changed")
    if kind == "correction" and not _load(d / "published.json"):
        raise StoryError(f"{slug} is not on record as published. If it is public, note where with "
                         "`published` first; if not, file a new story under another slug, with its own "
                         "review and request")
    story = build(plan, eng)
    if kind == "correction":
        if not story["ok"]:
            raise StoryError("the records no longer carry this story: retract it")
        _store(story, plan)
    _save(d / "notices.json", [*_notices(d), {
        "kind": kind, "text": clean(text), "date": (today or date.today()).isoformat(),
        "text_sha256": sha(_stored(slug))}])
    _save(d / "final.html", _page(d, story))
    return _load(d / "published.json") or []


def published(slug: str, url: str) -> list[str]:
    """Remember where the owner published the story, so a correction can reach it."""
    if not re.fullmatch(r"https://[^\s<>\"']+", url):
        raise StoryError("give the full https address")
    d = _dir(slug)
    if not _signed(d / "final.html"):
        raise StoryError("this text is not released: the owner has to sign it first. If it is already "
                         "public, take it down")
    urls = sorted({*(_load(d / "published.json") or []), url})
    _save(d / "published.json", urls)
    return urls


def outside_text(slug: str, eng: engine.Engine | None = None) -> tuple[list[str], list[str]]:
    """(passages others wrote that are in the text, titles of the votes it counts). The owner reads
    both before releasing: is every passage harmless, and is every title about the subject?"""
    story = build(_load(_dir(slug) / "plan.json"), eng)
    return story["quoted"], story["titles"]


def _page(d: Path, story: dict) -> str:
    return as_html({**story, **_load(d / "data-as-of.json")}, _reply(d),
                   _publisher(), _notices(d))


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
    out += [f"<p class=note role=note><strong>{e(n['kind'].capitalize())}, {e(n['date'])}.</strong> "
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
        out.append(f"<p>We asked for comment on {e(reply['asked'])} and gave time until "
                   f"{e(reply['deadline'])}."
                   + (" The request was about the text before its correction." if notices else "")
                   + ("" if reply["answers"] else " We had received no answer by then. Silence is "
                      "not agreement.") + "</p>")
        for a in reply["answers"]:
            older = "" if a["text_sha256"] == reply["text_sha256"] else " to an earlier version of this text"
            out.append(f"<p>Answer of {e(a['date'])}{older}:</p><blockquote>" + "<br>".join(
                e(clean(x)) for x in a["text"].splitlines() if clean(x)) + "</blockquote>")
    asked = story.get("queries")
    if asked and not gone:
        out.append(f"<p class=src>The AI system asked the record {asked:,} questions before it chose "
                   "this. The more one asks, the more often something stands out by chance.</p>")
    out.append(f"<h2>Who answers for this</h2><p>{e(who['name'])} answers for this text. It is released "
               "only together with a valid signature (the file final.html.sig). "
               f"Contact: {e(who['contact'])}. Corrections: {e(who['corrections'])}.</p>"
               f"<p class=src>Data as of {e(story['engine_built_at'][:10])}.</p></main></html>")
    return "\n".join(out)
