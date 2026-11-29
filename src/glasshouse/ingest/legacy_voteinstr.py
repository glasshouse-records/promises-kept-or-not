"""Legacy (July 2022 - June 2023) N-PX votes in the 'Vote Instruction' HTML-table layout
(First Trust ETF IV, 0001445546-23-005285). legacy_format 'voteinstr', QUARANTINED: it is not in
`ledger.PROMOTED_LEGACY_FORMATS`, and this module is a single parser (no second parser, no
agreement gate, no ingest wiring yet), so nothing here reaches a release.

Contract: docs/research/legacy-npx.md, "Vote Instruction HTML-table layout". In short:

V1  A document is this layout iff one table row's non-empty cells are exactly, in order,
    Proponent | Proposal Text | Vote Instruction | Voted | Vote Against Management.
V2  A fund heading is a `<p>` whose style has `border-top: Black`, or a one-value table row
    whose cell has it (the first table of the filing). Text: tags removed, entities decoded,
    whitespace collapsed. A table end clears the fund.
V3  A meeting is five consecutive rows: issuer; `Ticker: X` (X may be empty); `Primary CUSIP: X`
    (letters/digits); `Meeting Date: DD-Mon-YY` (a real date); the V1 header. Any deviation
    kills the meeting (counted).
C1  The filing's second table (SEC captions) is dispatched per meeting by its CUSIP line:
    `CUSIP: X` (not `Primary CUSIP:`) then `Shareholder meeting date: DD-Mon-YY`, then the
    header row CAPTION_HEADER (the five SEC caption sentences: matter | proposed by | cast? |
    how cast | for/against management). Each meeting matches exactly one contract; an identity
    of one with the header of the other is `drop_meeting_layout`, never read.
C2  A caption row has five values in the order text, proponent, Voted, vote, against; the same
    closed vocabularies and drops as V4 apply.
V4  A proposal row has exactly five non-empty values: proponent (Management | Shareholder),
    proposal text, vote instruction (closed list), Voted (Yes | No), Vote Against Management
    (Yes | No). Anything else is dropped and counted. Voted = No: nothing was cast, dropped.
    The management recommendation is not printed, so `rec` is '' (never inferred); the
    Yes/No against-management flag is kept as printed in `for_against`. There is no item
    number (`proposal_id` ''), no country, no meeting type, no meeting status.

`parse(text)` returns rows with exactly `legacy_issueno.KEYS`; `parse_stats(text)` a Counter.
"""

from __future__ import annotations

import html as _html
import re
from collections import Counter
from datetime import datetime

LEGACY_FORMAT = "voteinstr"
HEADER = ("Proponent", "Proposal Text", "Vote Instruction", "Voted", "Vote Against Management")
CAPTION_HEADER = ("Brief identification of matter voted on",
                  "Whether the matter voted on was proposed by the issuer or by a security holder",
                  "Whether the Fund cast its vote on the matter",
                  "How the Fund cast its vote on the matter",
                  "Whether the Fund voted for or against management")
VOTES = ("For", "Against", "Abstain", "Withhold", "One Year", "Two Years", "Three Years")
_PROPONENTS = ("Management", "Shareholder")
_YES_NO = ("Yes", "No")

_EVENT = re.compile(
    r"<tr\b[^>]*>(?P<tr>.*?)</tr\s*>"
    r"|<p\b[^>]*border-top:\s*Black[^>]*>(?P<head>.*?)</p\s*>"
    r"|(?P<end></table\s*>)",
    re.I | re.S)
_CELL = re.compile(r"<td\b(?P<attrs>[^>]*)>(?P<body>.*?)(?:</td\s*>|(?=<td\b)|$)", re.I | re.S)
_TAG = re.compile(r"<[^>]*>")
_WS = re.compile(r"\s+")
_DATE = re.compile(r"^(\d{1,2})-([A-Za-z]{3})-(\d{2})$")
_CUSIP = re.compile(r"^[A-Za-z0-9]+$")


def _text(raw: str) -> str:
    return _WS.sub(" ", _html.unescape(_TAG.sub("", raw)).replace("\xa0", " ")).strip()


def _row(body: str) -> tuple[list[str], bool]:
    """(non-empty cell values, whether the first of them sits in a bordered banner cell)."""
    vals, banner = [], False
    for m in _CELL.finditer(body):
        v = _text(m.group("body"))
        if v:
            if not vals:
                banner = "border-top: Black" in m.group("attrs")
            vals.append(v)
    return vals, banner


def _events(text: str):
    """('row', values, banner) | ('head', text) | ('end',), in document order."""
    for m in _EVENT.finditer(text):
        if m.group("tr") is not None:
            vals, banner = _row(m.group("tr"))
            if vals:
                yield "row", vals, banner
        elif m.group("head") is not None:
            yield "head", _text(m.group("head"))
        else:
            yield "end",


def is_voteinstr(text: str) -> bool:
    if "Vote Against Management" not in text:
        return False
    return any(e[0] == "row" and tuple(e[1]) == HEADER for e in _events(text))


def _date(s: str) -> str | None:
    m = _DATE.match(s)
    if not m:
        return None
    try:
        d = datetime.strptime(f"{m.group(1)}-{m.group(2).title()}-{m.group(3)}", "%d-%b-%y")
    except ValueError:
        return None
    return d.strftime("%m/%d/%Y")


def _label(vals: list[str], label: str) -> str | None:
    if len(vals) == 1 and vals[0].startswith(label):
        return vals[0][len(label):].strip()
    return None


def _run(text: str) -> tuple[list[dict], Counter]:
    stats: Counter = Counter()
    out: list[dict] = []
    fund: str | None = None
    ident: dict | None = None        # the meeting being identified: issuer, ticker, sid, date, lay
    mode: dict | None = None         # the open meeting (identity fields + layout), or None

    def kill(reason: str) -> None:
        nonlocal ident, mode
        ident, mode = {"skip": True}, None   # the rest of this meeting is not read
        stats[reason] += 1

    for ev in _events(text):
        if ev[0] == "head":
            fund, ident, mode = ev[1] or None, None, None
            continue
        if ev[0] == "end":
            fund, ident, mode = None, None, None
            continue
        _, vals, banner = ev
        if len(vals) == 1 and banner:
            fund, ident, mode = vals[0], None, None
            continue
        if tuple(vals) in (HEADER, CAPTION_HEADER):
            lay = "V" if tuple(vals) == HEADER else "C"
            if ident is not None and "skip" in ident:
                ident = None
            elif ident is not None and "date" in ident and fund:
                if ident["lay"] == lay:
                    mode = ident
                    stats["meetings"] += 1
                else:                       # identity of one table, header of the other
                    stats["drop_meeting_layout"] += 1
                ident = None
            else:
                kill("drop_meeting_identity" if fund else "drop_meeting_no_fund")
            continue
        if len(vals) == 1:
            v = vals[0]
            if ident is not None and "skip" in ident:          # a dead meeting
                if v.startswith(("Shareholder meeting date:", "Meeting Date:", "Ticker:")):
                    continue
            elif ident is not None:                            # a meeting is being identified
                steps = len([k for k in ident if k != "lay"])
                if steps == 2:                                 # the CUSIP line names the layout
                    lay = ("V" if v.startswith("Primary CUSIP:")
                           else "C" if v.startswith("CUSIP:") else None)
                    want = {"V": "Primary CUSIP:", "C": "CUSIP:"}.get(lay, "Primary CUSIP:")
                    if lay:
                        ident["lay"] = lay
                else:
                    want = {1: "Ticker:", 3: ("Meeting Date:" if ident.get("lay") == "V"
                                              else "Shareholder meeting date:")}[steps]
                got = _label(vals, want)
                if got is None:
                    if v.startswith(("Ticker:", "Primary CUSIP:", "CUSIP:", "Meeting Date:",
                                     "Shareholder meeting date:")):
                        kill("drop_meeting_identity")
                        continue
                    # an unlabelled value: a fresh issuer line; the unfinished one is lost
                    stats["drop_meeting_identity"] += 1
                    ident, mode = {"issuer": v}, None
                    continue
                if steps == 2 and not _CUSIP.match(got):
                    kill("drop_meeting_identity")
                    continue
                if steps == 3:
                    got = _date(got)
                    if got is None:
                        kill("drop_meeting_identity")
                        continue
                ident[("ticker", "sid", "date")[steps - 1]] = got
                continue
            ident, mode = {"issuer": v}, None                  # a fresh issuer line
            continue
        if mode is None:
            continue                                           # furniture
        if len(vals) != 5:
            stats["drop_row_columns"] += 1
            continue
        if mode["lay"] == "V":
            who, prop, vote, voted, against = vals
        else:
            prop, who, voted, vote, against = vals
        if (who not in _PROPONENTS or vote not in VOTES or voted not in _YES_NO
                or against not in _YES_NO):
            stats["drop_row_vocabulary"] += 1
            continue
        if voted == "No":
            stats["drop_not_voted"] += 1
            continue
        out.append({
            "fund_heading": fund, "issuer_name": mode["issuer"], "ticker": mode["ticker"],
            "security_id": mode["sid"], "meeting_date": mode["date"], "meeting_status": "",
            "meeting_type": "", "country": "", "proposal_id": "", "proposal_text": prop,
            "proponent": who, "rec": "", "vote": vote, "for_against": against})
        stats["rows"] += 1
    return out, stats


def parse(text: str) -> list[dict]:
    return _run(text)[0]


def parse_stats(text: str) -> Counter:
    return _run(text)[1]

