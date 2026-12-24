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
# An organisation says what it is ("First Bank of X", "Higher One, Incorporated"). A name that
# does not could be a person's, put in the wrong column: it is left out.
_ORGANISATION = re.compile(r"banc|bank|corp|incorporated|inc\b|company|companies|trust|holding|group"
                           r"|financial|limited|\bco\b|capital|credit|invest|branch|\bs\.?p\.?a\b|\bl\.?p\b|\bl\.?l\.?c|\bplc\b|\bltd|association|\bs\.?a\.?\b|\ba\.?g\.?\b"
                           r"|\bn\.?[av]\.?\b|^BCCI$|^morgan stanley,", re.IGNORECASE)


def may_be_a_person(name: str) -> bool:
    return not _ORGANISATION.search(name)


def fetch() -> list[EnforcementAction]:
    """The Federal Reserve's whole list of today. Raises when it cannot be read whole."""
    text = http.get(CSV_URL, timeout=60).text
    reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")))
    missing = COLUMNS - {(f or "").strip() for f in reader.fieldnames or []}
    if missing:
        # Without them people, ended orders and links could no longer be told apart.
        raise ValueError(f"the Federal Reserve list changed its columns: {sorted(missing)} missing")
    actions: dict[tuple, EnforcementAction] = {}
    for n, raw in enumerate(reader, 1):
        if None in raw.values():
            raise ValueError(f"Federal Reserve list is cut off in row {n}")
        row = {(k or "").strip(): (v or "").strip() for k, v in raw.items() if k}
        name, day = row["Banking Organization"], _iso(row["Effective Date"])
        # The action in the list's words, without the asides that name people.
        action = " ".join(re.sub(r"\([^)]*\)", " ", row["Action"]).split()).rstrip(".")
        if (row["Individual"] or may_be_a_person(name) or not day or not action
                or action.lower().startswith("notice")):       # a notice is an accusation
            continue
        ended = _iso(row["Termination Date"])
        if row["Termination Date"] and not ended:
            raise ValueError(f"Federal Reserve list: unreadable termination date in row {n}")
        link, ref = _link(row["URL"]), f"FRB {action} {day}"
        if (name, day, ref) in actions and actions[(name, day, ref)].source_url != link:
            ref += f" {link.rsplit('/', 1)[-1]}"           # two orders of one day
        actions[(name, day, ref)] = EnforcementAction(
            agency=AGENCY, company_name=name, action_date=day,
            resolution_type="administrative_action", primary_ref=ref,
            description=(f"Terminated {ended} according to the same list. " if ended else "")
            + action + ".", source_url=link, retrieval_date=date.today().isoformat())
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
