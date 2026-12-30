"""EPA ECHO — environmental enforcement cases (bulk, weekly).

Source: https://echo.epa.gov/files/echodownloads/case_downloads.zip — EPA's
own weekly CSV dump of ICIS FE&C enforcement cases (free, public, no key).
Honest access: one bulk download, standard UA with contact.

SCOPE, precision-first (a false data point is fatal):
  • Only defendants whose normalized name EXACTLY equals one of the curated
    fossil-fuel companies (fossil.py — the hand-verified seed). Subsidiaries
    ("BP PRODUCTS NORTH AMERICA") do NOT match parents ("BP plc"): parent
    attribution is a human judgment, so we undercount rather than guess.
  • Only CONCLUDED cases: EPA's own status says so, an assessed penalty > 0 AND a
    case-status date AND the defendant named in the settlement. This excludes open matters and the
    multi-PRP Superfund pileups where a major appears among dozens of parties
    with no penalty of its own (seen on the first live row inspected).
  • Judicial → civil_violation; Administrative → administrative_action
    (METHODOLOGY's legal table lists EPA under civil violation). Criminal and
    anything else is SKIPPED — outcome semantics are ambiguous in bulk.
  • company_name is the defendant AS FILED (verbatim provenance); every row
    carries the ECHO case-report URL and the case number as primary_ref.

The real CSVs contain NUL bytes; the reader strips them.
"""

from __future__ import annotations

import csv
import io
import logging
import re
import zipfile
from datetime import datetime
from pathlib import Path

from .. import fossil, http
from ..entities import normalize_name
from ..http import DATA_DIR, download
from ..ledger import EnforcementAction

logger = logging.getLogger(__name__)

AGENCY = "EPA (ECHO)"
ECHO_ZIP_URL = "https://echo.epa.gov/files/echodownloads/case_downloads.zip"
CACHE = DATA_DIR / "echo" / "case_downloads.zip"
# By case number: EPA answers "invalid" when the activity id stands here (all links until 2026-12-29).
CASE_REPORT = "https://echo.epa.gov/enforcement-case-report?id={case_no}"

CONCLUDED = {"Closed", "Concluded", "Final Order Issued", "Final Order Entered"}


def _is(name: str) -> str:
    """The name to compare, or '' when it could be a person's: `normalize_name` drops single
    letters, so "HESS, J." equalled the Hess Corporation, and "HESS" alone is a surname."""
    words = re.findall(r"[a-z0-9]+", name.lower())
    if len(words) < 2 or any(len(w) == 1 and w.isalpha() for w in words):
        return ""
    return normalize_name(name)


# Same name, other company. The day from which a defendant so called can be the listed company;
# '' = never: EPA's "Imperial Oil Company" is an oil blender in Morganville, New Jersey (02-1990-0237),
# and Phillips 66 was "a division of Phillips Petroleum" (06-1995-0203) until its own listing.
_LISTED_SINCE = {normalize_name("Imperial Oil Ltd"): "", normalize_name("Phillips 66"): "2012-05-01",
                 normalize_name("Marathon Petroleum Corp"): "2011-07-01"}
# Curated targets: normalized names of the hand-verified fossil companies.
_TARGETS = {normalize_name(n) for n in fossil.FOSSIL_FUEL_CUSIPS.values()}


def namesake(name: str, day: str) -> bool:
    since = _LISTED_SINCE.get(normalize_name(name), "0")
    return not since or day < since


def _rows(zf: zipfile.ZipFile, member: str):
    """Stream a CSV member, tolerating the NUL bytes present in real files."""
    with zf.open(member) as fh:
        text = io.TextIOWrapper(fh, encoding="latin-1", errors="replace")
        yield from csv.DictReader(line.replace("\0", "") for line in text)


def _iso(mdY: str) -> str:
    try:
        return datetime.strptime((mdY or "").strip(), "%m/%d/%Y").date().isoformat()
    except ValueError:
        return ""


def parse(zip_path: Path) -> list[EnforcementAction]:
    with zipfile.ZipFile(zip_path) as zf:
        # Pass 1 — defendants: which activities name a curated company IN THE
        # SETTLEMENT, and how many defendants each activity has (for context).
        matched: dict[str, dict[str, str]] = {}    # activity_id -> {company: name as filed}
        n_defs: dict[str, int] = {}
        for r in _rows(zf, "CASE_DEFENDANTS.csv"):
            aid = (r.get("ACTIVITY_ID") or "").strip()
            if not aid:
                continue
            n_defs[aid] = n_defs.get(aid, 0) + 1
            if (r.get("NAMED_IN_SETTLEMENT_FLAG") or "").strip() != "Y":
                continue
            name = (r.get("DEFENDANT_NAME") or "").strip()
            if _is(name) in _TARGETS:
                matched.setdefault(aid, {}).setdefault(normalize_name(name), name)

        # Pass 2 — the cases themselves, precision-filtered.
        out: list[EnforcementAction] = []
        for r in _rows(zf, "CASE_ENFORCEMENTS.csv"):
            aid = (r.get("ACTIVITY_ID") or "").strip()
            names = matched.get(aid)
            if not names:
                continue
            typ = (r.get("ACTIVITY_TYPE_DESC") or "").strip()
            if typ == "Judicial":
                resolution = "civil_violation"
            elif typ.startswith("Administrative"):
                resolution = "administrative_action"
            else:
                continue                       # criminal / other: skipped (ambiguous)
            try:
                penalty = int(float(r.get("TOTAL_PENALTY_ASSESSED_AMT") or 0))
            except ValueError:
                penalty = 0
            date = _iso(r.get("CASE_STATUS_DATE") or "")
            if penalty <= 0 or not date or (r.get("ACTIVITY_STATUS_DESC") or "").strip() \
                    not in CONCLUDED:
                continue                       # not a concluded, penalized case
            case_no = (r.get("CASE_NUMBER") or "").strip()
            # EPA's outcome, not its free text or the case title: both name people.
            outcome = (r.get("ENF_OUTCOME_DESC") or "Final Order With Penalty").strip()
            multi = (f" [{n_defs.get(aid, 1)} defendants; the amount is the case's, not this one's]"
                     if n_defs.get(aid, 1) > 1 else "")
            for name in names.values():
                if namesake(name, date):
                    continue
                out.append(EnforcementAction(
                    agency=AGENCY, company_name=name,
                    resolution_type=resolution, action_date=date,
                    penalty_usd=penalty, primary_ref=case_no,
                    description=outcome + multi,
                    source_url=CASE_REPORT.format(case_no=case_no)))
    return out


def fetch() -> list[EnforcementAction]:
    """Today's weekly bulk file. Always downloaded: a kept copy would show withdrawn cases
    under today's date for ever."""
    new = CACHE.with_name("new.zip")
    new.unlink(missing_ok=True)
    download(ECHO_ZIP_URL, new)
    if not zipfile.is_zipfile(new):
        raise http.SourceError("EPA's file is not a complete zip")
    actions = parse(new)
    new.replace(CACHE)
    return actions
