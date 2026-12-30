"""Federal Reserve Board enforcement actions (bulk CSV) → ledger.

The Fed publishes its full enforcement-action history as CSV. These cover
the BANKS THEMSELVES — an institution's own record vs. its marketing is a
first-class finding class. Fed actions are administrative (written
agreements, cease-and-desist, civil money penalties), recorded as
`administrative_action`; the description is the list's own action type.
The list also holds orders against people, notices (accusations) and asides
that name people: none of them is recorded.
"""

from __future__ import annotations

import csv
import io
import logging
import re
from datetime import date, datetime

from .. import http
from ..ledger import EnforcementAction

logger = logging.getLogger(__name__)

AGENCY = "Federal Reserve"
CSV_URL = "https://www.federalreserve.gov/supervisionreg/files/enforcementactions.csv"
PUBLIC_URL = "https://www.federalreserve.gov/supervisionreg/enforcementactions.htm"


COLUMNS = {"Effective Date", "Termination Date", "Individual", "Banking Organization", "Action",
           "URL"}
# An organisation says what it is, in whole words, in its own name: the text before the first comma
# and a legal form right after it ("Higher One, Incorporated"). A place or an employer that follows
# says nothing about the name. What does not say so could be a person in the wrong column (Burbank,
# Banks, Branch and Co are surnames too): it is left out.
_ORGANISATION = re.compile(
    r"\b(?:bank|banka|banking|bank(?:ers|shares|corp|group)|banc|banc[ao]|banque|\w*banco?rp\w*|\w*banc(?:shares?|group)"
    r"|corp|corporation|incorporated|inc|company|companies|holdings?|group|financial|limited|capital|credit"
    r"|investments?|plc|ltd|association|savings|trust (?:company|co)|bcci|l\.?l\.?c)\b|& co\b"
    r"|\b(?:n\.a|s\.a|l\.p|a\.g|s\.p\.a)\.?$", re.IGNORECASE)
# "Co" is a legal form, "CO" is Colorado.
_LEGAL_FORM = re.compile(r"\s*(?i:inc|incorporated|n\.?a|l\.?l\.?c|l\.?p|ltd|limited|s\.?a|p\.?l\.?c|corp|corporation"
                         r"|national association|(?-i:Co))\b(?!-)")
_BANK_NAME = re.compile(r"[A-Za-z]Bank\b|\bBank[A-Z]|\bAG\b")        # EagleBank, BankFirst, Commerzbank AG
# Names on the real list (read December 2026) that do not say what they are.
_KNOWN = re.compile(
    r"^(?:Morgan Stanley|UBS|UniCredit|Allied Irish Banks|BankFirst|Combanc|Community Banks of|Countricorp"
    r"|Cooperatieve Centrale|Florida First City Banks|Lake Shore MHC|Mashreqbank PSC|Midwest Bankcentre"
    r"|Skandinaviska Enskilda|Soci\u00e9t\u00e9 G\u00e9n\u00e9rale|The NorCrown Trust|TransPecos Banks|Turkiye Cumhuriyeti)\b",
    re.IGNORECASE)
_PERSON = re.compile(r"\b(?:Jr|Sr|Mr|Mrs|Ms|Dr)\b\.?|\b(?i:former|employees?(?! stock)|officers?|directors?|president|chairman"
                     r"|chief|manager|partner|affiliated part(?:y|ies))\b")
_TWO_WORDS = re.compile(r"(?!The )[A-Z][A-Za-z.]*(?: [A-Z]\.?)? [A-Z][A-Za-z]+")
# The list's own action words. Anything else in that column can be a person's name.
_ACTION = re.compile(
    r"(?:Amendment (?:to|of) [\w/ ,]*?\d{4} (?:Office of Thrift Supervision )?)?"
    r"(?:Order to Cease and Desist|Order to Terminate Activities|Cease and Desist(?: Order)?|Consent Order"
    r"|Written Agreement|Prompt Corrective Action|Order)"
    r"|Civil Money Penalty(?:,? *\$?[\d.,]*\d(?: million)?(?: & \$[\d,]*\d)*)?", re.IGNORECASE)


# "Civil Money Penalty $600,000 (collectively with ...)": the sum is not this organisation's alone.
_SHARED = re.compile(r"\b(?:collectively|jointly)\b", re.IGNORECASE)


def may_be_a_person(name: str) -> bool:
    own, _, rest = name.partition(",")
    form = _LEGAL_FORM.match(rest)
    own = re.split(r"\(| [-\u2013\u2014] ", own)[0].strip()
    first = re.split(r" (?i:and) ", own)[0]                # "Jane Doe and Example Bank", not "Wayne Bank and Trust"
    if first != own and _TWO_WORDS.fullmatch(first) and not _ORGANISATION.search(first):
        return True
    return bool(_PERSON.search(name)) or not (
        form or _ORGANISATION.search(own) or _BANK_NAME.search(own) or _KNOWN.search(name))


def _action(text: str) -> str:
    """The action in the list's words, without the asides that name people."""
    found = [" ".join(m.split()) for m in _ACTION.findall(re.sub(r"\([^)]*\)", " ", text))]
    return ", ".join(dict.fromkeys(found)) or "Enforcement action"


def fetch() -> list[EnforcementAction]:
    """The Federal Reserve's whole list of today. Raises when it cannot be read whole."""
    today, body = date.today().isoformat(), http.get(CSV_URL, timeout=60).content
    try:
        text = body.decode("utf-8")
    except UnicodeDecodeError:
        text = body.decode("cp1252")
    reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")))
    missing = COLUMNS - {(f or "").strip() for f in reader.fieldnames or []}
    if missing:
        # Without them people, ended orders and links could no longer be told apart.
        raise http.SourceError(f"the Federal Reserve list changed its columns: {sorted(missing)} missing")
    actions: dict[tuple, EnforcementAction] = {}
    for n, raw in enumerate(reader, 1):
        if None in raw.values():
            raise http.SourceError(f"Federal Reserve list is cut off in row {n}")
        row = {(k or "").strip(): (v or "").strip() for k, v in raw.items() if k}
        name, day = row["Banking Organization"], _iso(row["Effective Date"])
        if (row["Individual"] or may_be_a_person(name) or not "" < day <= today or not row["Action"]
                or re.match(r"notice|prohibition", row["Action"], re.IGNORECASE)):
            # a notice is an accusation, a prohibition an order against a person
            continue
        action = _action(row["Action"])
        ended = _iso(row["Termination Date"])
        if row["Termination Date"] and not ended:
            raise http.SourceError(f"Federal Reserve list: unreadable termination date in row {n}")
        link, ref = _link(row["URL"]), f"FRB {action} {day}"
        said = (f"Terminated {ended} according to the same list. " if ended else "") + action + "." + (
            " The sum was assessed on several parties together." if _SHARED.search(row["Action"]) else "")
        if (same := actions.get((name, day, ref))) and same.source_url != link:
            ref += f" {link.rsplit('/', 1)[-1]}"           # two orders of one day
        first, k = ref, 1
        while (same := actions.get((name, day, ref))) and same.description != said:
            k += 1                                         # ... announced on one page (JPMorgan, 2013-01-14)
            ref = f"{first} ({k})"
        actions[(name, day, ref)] = EnforcementAction(
            agency=AGENCY, company_name=name, action_date=day,
            resolution_type="administrative_action", primary_ref=ref,
            penalty_usd=None, description=said, source_url=link, retrieval_date=today)
    logger.info("Federal Reserve: %d enforcement actions", len(actions))
    return list(actions.values())


def _link(url: str) -> str:
    """The case's own page at the Federal Reserve. The list writes older links as bare paths,
    and 'DNE' where no page exists: those rows link to the list itself, which shows them."""
    path = re.sub(r"^(https?:)?//(www\.)?federalreserve\.gov/|^www\.federalreserve\.gov/", "/", url,
                  flags=re.IGNORECASE)
    if re.fullmatch(r"/?[A-Za-z0-9_-][A-Za-z0-9_./-]*\.(htm|html|pdf)", path):
        return "https://www.federalreserve.gov/" + path.lstrip("/")
    return PUBLIC_URL


def _iso(d: str) -> str:
    """'MM/DD/YYYY' or 'YYYY-MM-DD' as a real ISO day; '' for anything else."""
    for form in ("%m/%d/%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(d.strip(), form).date().isoformat()
        except ValueError:
            continue
    return ""
