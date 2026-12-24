"""The commitments ledger (Phase 2): what institutions SAY, versioned.

Each institution's published commitment documents (stewardship / proxy-voting
policies, ESG reports) are configured in config/institutions.yaml:

    blackrock:
      commitments:
        - label: investment-stewardship-global-principles
          url: https://www.blackrock.com/...pdf

Every fetch is content-hashed; a document only gets a new ledger row when its
content actually changes. Historical versions come from the Wayback Machine
(CDX API). Silent edits between versions are findings in themselves —
`glasshouse report policy-edits` lists every document with >1 version.

Every hypocrisy claim quotes the institution's own archived words with a
date; this module is where those words and dates come from.
"""

from __future__ import annotations

import hashlib
import logging
import re
import sqlite3
from datetime import date, datetime
from html import unescape
from pathlib import Path

from .. import http
from ..contradictions import (
    IDENTITY_VERSION,
    body_spec,
    bound_body,
    extract_text,
    identity_hash_from_file,
)

logger = logging.getLogger(__name__)

CDX_URL = "https://web.archive.org/cdx/search/cdx"
COMMITMENTS_DIR = http.DATA_DIR / "commitments"

_EXT_BY_TYPE = {"application/pdf": ".pdf", "text/html": ".html", "text/plain": ".txt"}


def _ext_for(content_type: str, url: str) -> str:
    base = (content_type or "").split(";")[0].strip().lower()
    if base in _EXT_BY_TYPE:
        return _EXT_BY_TYPE[base]
    suffix = Path(url.split("?")[0]).suffix
    return suffix if suffix else ".bin"


# Error-page signatures. A rotted policy URL returns (or Wayback captured) an
# HTML 404/error page; recording it as a "policy version" is provenance rot —
# found 2026-06 when 6 of 7 archived Vanguard versions were the site's 404
# page, masquerading as policy drift and silently killing the contradiction
# engine for that institution.
_ERROR_SIGNATURES = (
    "404 error", "page not found", "page cannot be found", "page isn't available",
    "404 - ", "error 404", "not found | ", "access denied", "forbidden",
    "request rate threshold", "undeclared automated tool",
)


def looks_like_error_page(content: bytes, content_type: str = "") -> bool:
    """True if content is an HTML error/404 page rather than a real document.

    Only inspects HTML-ish payloads (a real PDF's bytes won't trip these).
    Checks the <title> and document head, where error pages announce
    themselves, not the whole body (a real policy may discuss '404'
    nowhere meaningful)."""
    base = (content_type or "").split(";")[0].strip().lower()
    head = content[:2000].decode("utf-8", "replace").lower()
    is_html = base in ("text/html", "application/xhtml+xml") or head.lstrip().startswith(
        ("<!doctype html", "<html"))
    if not is_html:
        return False
    title = ""
    m = re.search(r"<title[^>]*>(.*?)</title>", head, re.DOTALL)
    if m:
        title = m.group(1)
    hay = title + " " + head[:600]
    return any(sig in hay for sig in _ERROR_SIGNATURES)


def content_is_pdf(content: bytes, content_type: str = "", url: str = "") -> bool:
    return content.startswith(b"%PDF") or "pdf" in (content_type or "").lower()


def pdf_looks_truncated(content: bytes, declared_length: str | None = None) -> bool:
    """True if a live PDF download stopped short.

    Two independent signs: fewer bytes than the server's Content-Length, or a
    %PDF file with no %%EOF marker in its tail (every complete PDF ends with
    one). Seen 2026-11-17 on T. Rowe's TRPA guidelines ("Cannot find Root
    object in pdf"). Unreadable text falls back to byte identity, so a partial
    file would otherwise be filed as a new policy version."""
    try:
        if declared_length and len(content) < int(declared_length):
            return True
    except ValueError:
        pass
    return content.startswith(b"%PDF") and b"%%EOF" not in content[-1024:]


def breaks_off(content: bytes, content_type: str = "", url: str = "",
               declared_length: str | None = None) -> str:
    """Why this download is not whole ('' = nothing says so). All 82 web pages in the
    archive end with their closing tag."""
    if content_is_pdf(content, content_type, url):
        said = (declared_length or "").strip()        # a server can write anything there
        return (f"truncated PDF ({len(content)} bytes, declared {said if said.isdecimal() else 'nothing usable'})"
                if pdf_looks_truncated(content, declared_length) else "")
    if b"<html" in content[:4000].lower() and b"</html" not in content.lower():
        return f"the page breaks off after {len(content)} bytes"
    return ""


# --- Version identity -------------------------------------------------------
# A "version" is a change in what the institution SAYS, not a change in bytes.
# BNY's policy page is served behind Akamai, whose mPulse beacon carries a
# per-REQUEST token: two captures of an unchanged policy hash differently.
# Deduping on raw bytes therefore filed phantom versions (8 of BNY's 10), and
# with a daily capture cron that would compound every single day. Raw sha256
# still records byte-integrity of what we stored; THIS decides what counts as
# a new version.

_SCRIPT_STYLE = re.compile(r"(?is)<(script|style|noscript)\b.*?</\1\s*>")
_TAG = re.compile(r"(?s)<[^>]+>")
_MIN_TEXT = 200        # below this, extraction is untrustworthy — see policy_text()


def html_to_text(raw: str) -> str:
    """Visible prose from an HTML page: no markup, no script bodies.

    Used on both sides of the archive — the capture path (to decide what is a
    new version) and the analysis path (the commitment scorer must weigh
    promise language, not navigation markup)."""
    txt = _SCRIPT_STYLE.sub(" ", raw)
    txt = _TAG.sub(" ", txt)
    txt = unescape(txt)
    return re.sub(r"\s+", " ", txt).strip()


def policy_text(content: bytes, content_type: str = "", url: str = "", quiet: bool = False) -> str:
    """The readable policy text of a snapshot, or '' if it can't be read.

    An empty return is deliberate and load-bearing: callers must fall back to
    byte identity rather than treat every unreadable document as the same
    version. Over-counting versions is recoverable; silently merging two
    genuinely different policies is not."""
    ext = _ext_for(content_type, url)
    if ext == ".pdf":
        try:
            from io import BytesIO

            from pypdf import PdfReader

            reader = PdfReader(BytesIO(content))
            text = "\n".join((page.extract_text() or "") for page in reader.pages)
        except Exception as exc:
            (logger.debug if quiet else logger.warning)(
                "policy-text extraction failed (%s): %s", url, exc)
            return ""
        return re.sub(r"\s+", " ", text).strip()
    raw = content.decode("utf-8", "replace")
    base = (content_type or "").split(";")[0].strip().lower()
    if base in ("text/html", "application/xhtml+xml") or raw.lstrip()[:200].lower().startswith(
            ("<!doctype html", "<html")):
        return html_to_text(raw)
    return re.sub(r"\s+", " ", raw).strip()


def version_identity(content: bytes, content_type: str = "", url: str = "",
                     quiet: bool = False) -> tuple[str, str]:
    """(raw_sha256, text_sha256). text_sha256 is '' when the text could not be
    read or is too short to trust — the caller then dedupes on bytes."""
    raw_sha = hashlib.sha256(content).hexdigest()
    text = policy_text(content, content_type, url, quiet=quiet)
    if len(text) < _MIN_TEXT:
        return raw_sha, ""
    return raw_sha, hashlib.sha256(text.encode()).hexdigest()


# --- Manager-originated dating evidence -------------------------------------
# Our own sha256 is a statement by US about OUR custody; a Wayback timestamp is
# the Internet Archive's statement about when IT looked (and Weinhoffer v. Davie
# Shoring, 5th Cir. 2022, held such captures are not self-authenticating). The
# strongest dating evidence in the corpus was never ours to make: 61 of 62
# archived PDFs carry /CreationDate and /Producer written by the MANAGER'S own
# software, every one preceding its capture, median lag 79 days, zero
# inversions. Extracting it costs nothing and cannot be dismissed as ours.
#
# It is NOT proof of publication — a file's creation date is not the day it went
# on a website — and nothing here may present it as such.

# The PDF format dates from 1993: an earlier /CreationDate is a placeholder some
# generators write for "no date" (two Neuberger Berman captures carry D:00010101).
PDF_EPOCH_YEAR = 1993
_PLACEHOLDER_DATE_SQL = (f"((doc_created_at != '' AND substr(doc_created_at, 1, 4) < '{PDF_EPOCH_YEAR}')"
                         f" OR (doc_modified_at != '' AND substr(doc_modified_at, 1, 4) < '{PDF_EPOCH_YEAR}'))")

_PDF_DATE = re.compile(
    r"D:(\d{4})(\d{2})(\d{2})(\d{2})?(\d{2})?(\d{2})?"
    r"(?:([+-Z])(\d{2})'?(\d{2})?'?)?")


def _pdf_date_to_iso(raw: str | None) -> str:
    """PDF DocInfo date -> ISO-8601, or '' if it cannot be parsed.

    Never guesses. A half-read date published as corroboration would support a
    claim it does not actually make."""
    if not raw:
        return ""
    m = _PDF_DATE.match(str(raw).strip())
    if not m:
        return ""
    y, mo, d, hh, mm, ss, sign, oh, om = m.groups()
    if int(y) < PDF_EPOCH_YEAR:
        return ""                         # a placeholder (D:00010101), not a date
    try:
        stamp = (f"{int(y):04d}-{int(mo):02d}-{int(d):02d}"
                 f"T{int(hh or 0):02d}:{int(mm or 0):02d}:{int(ss or 0):02d}")
        datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%S")     # reject 2020-13-45
    except (TypeError, ValueError):
        return ""
    if sign in ("+", "-"):
        stamp += f"{sign}{int(oh or 0):02d}:{int(om or 0):02d}"
    elif sign == "Z":
        stamp += "+00:00"
    return stamp


def origin_metadata(content: bytes, content_type: str = "", url: str = "") -> dict:
    """What the document says about its own authorship. Empty strings, never
    None, and never an exception — a snapshot must still be archivable when its
    metadata is missing or its bytes are malformed."""
    out = {"doc_created_at": "", "doc_modified_at": "", "doc_producer": ""}
    if _ext_for(content_type, url) != ".pdf":
        return out
    try:
        from io import BytesIO

        from pypdf import PdfReader

        info = PdfReader(BytesIO(content)).metadata or {}
    except Exception:
        return out                       # unreadable: no claim, not a failure
    out["doc_created_at"] = _pdf_date_to_iso(info.get("/CreationDate"))
    out["doc_modified_at"] = _pdf_date_to_iso(info.get("/ModDate"))
    producer = info.get("/Producer") or info.get("/Creator") or ""
    out["doc_producer"] = str(producer)[:200]
    return out


def dating_is_consistent(doc_created_at: str, wayback_timestamp: str) -> bool:
    """False only when a document was authored AFTER the capture that contains
    it — which would mean the lineage is wrong. Unknown dates make no claim and
    so are consistent; this check may only ever falsify, never confirm."""
    if not doc_created_at or not wayback_timestamp:
        return True
    try:
        created = datetime.fromisoformat(doc_created_at).date()
        captured = datetime.strptime(wayback_timestamp[:8], "%Y%m%d").date()
    except ValueError:
        return True
    return created <= captured


# Share of five-word phrases in common, measured 2026-12-24 on the archive: 429 of 434 real new
# versions share 0.38 or more with another version of their document; of 15,228 pairs of two
# managers' documents 16 share 0.3 or more. The five complete rewrites need a person's yes.
MIN_SHARED_PHRASES = 0.3
# Of 154 pairs of one manager's distinct documents none passed for the other's next version
# with these two, and no real version was refused by them.
OTHER_DOCUMENT_CLOSER, SAME_POLICY = 0.2, 0.6


def _phrases(text: str) -> set[tuple[str, ...]]:
    words = re.findall(r"[a-z]+", (text or "").lower())
    return set(zip(words, words[1:], words[2:], words[3:], words[4:], strict=False)) if len(words) > 4 else set()


def _shared(a: set, b: set) -> float:
    return len(a & b) / min(len(a), len(b)) if a and b else 0.0


def _versions(conn: sqlite3.Connection, institution_id: str, doc_label: str) -> list[set]:
    """The phrases of each version on file, newest first."""
    return [_phrases(extract_text(Path(path))) for (path,) in conn.execute(
        "SELECT content_path FROM commitments WHERE institution_id=? AND doc_label=? AND superseded=0 "
        f"AND content_path != '' ORDER BY {_DAY_SQL} DESC, id DESC", (institution_id, doc_label))
        if Path(path).is_file()]


def _closest_other(conn: sqlite3.Connection, institution_id: str, doc_label: str,
                   now: set) -> tuple[float, str]:
    """The manager's other document that this page shares most with. The same policy printed
    in two places (a web page and a fund's annual filing) is not another document."""
    best, own = (0.0, ""), _versions(conn, institution_id, doc_label)
    for (label,) in conn.execute("SELECT DISTINCT doc_label FROM commitments WHERE institution_id=? "
                                 "AND doc_label != ?", (institution_id, doc_label)).fetchall():
        theirs = _versions(conn, institution_id, label)
        if theirs and max((_shared(a, b) for a in own for b in theirs), default=0) < SAME_POLICY:
            best = max(best, (_shared(theirs[0], now), label))
    return best


# Every one of the 557 captures on file has 12 or more of these words; a sign-in page has none.
_SUBJECT = re.compile(r"\b(?:vot(?:e|es|ed|ing)|prox(?:y|ies)|steward\w*|engage\w*)\b", re.IGNORECASE)
MIN_SUBJECT_WORDS = 5
MIN_KEPT_LENGTH = 0.5          # 8 of about 430 real successive versions were shorter: a person looks


def not_the_policy(conn: sqlite3.Connection, institution_id: str, doc_label: str,
                   content: bytes, content_type: str = "", url: str = "", day: str = "") -> str:
    """Why this page is probably not the policy ('' = nothing speaks against it).

    A captcha, sign-in, error or "back soon" page also answers "200 OK", and stored as a
    version it would read as if the manager had withdrawn its whole policy. A policy speaks of
    voting; a new version keeps many phrases of some earlier one, more than of the manager's
    other documents, and is not suddenly half as long as the one nearest in time (`day`,
    YYYYMMDD; today if empty).
    A refused page is kept, and a person can accept it."""
    raw, words = version_identity(content, content_type, url, quiet=True)
    on_file = conn.execute("SELECT sha256, text_sha256, content_path FROM commitments WHERE institution_id=? "
                           "AND doc_label=? AND superseded=0", (institution_id, doc_label)).fetchall()
    if any(r[0] == raw or words and r[1] == words for r in on_file):
        return ""                       # exactly a page already on file
    if looks_like_error_page(content, content_type):
        return "it reads like an error page"
    text = policy_text(content, content_type, url, quiet=True)
    spec = body_spec(institution_id, doc_label)
    if spec and text:
        text = bound_body(text, spec) or ""
        if not text:
            return "the markers of the policy's text are not on the page"
    now = _phrases(text)
    if len(_SUBJECT.findall(text)) < MIN_SUBJECT_WORDS:
        return "it cannot be read or hardly speaks of voting"
    length, kept = 0, 0.0
    for (path,) in conn.execute(
            "SELECT content_path FROM commitments WHERE institution_id=? AND doc_label=? "
            f"AND superseded=0 ORDER BY ABS(CAST({_DAY_SQL} AS INTEGER) - ?), id DESC",
            (institution_id, doc_label, int(day or date.today().strftime("%Y%m%d")))):
        old = extract_text(Path(path)) if path and Path(path).is_file() else ""
        if spec and old:
            old = bound_body(old, spec) or ""
        if before := _phrases(old):
            length = length or len(old)
            kept = max(kept, _shared(before, now))
    if not length:
        lost = on_file and not any(r[2] and Path(r[2]).is_file() for r in on_file)
        return "the files of the earlier versions are not on this computer, so nobody compared it" if lost else ""
    if kept < MIN_SHARED_PHRASES:
        return f"it shares only {kept:.0%} of its phrases with any version on file"
    closer, label = _closest_other(conn, institution_id, doc_label, now)
    if closer > kept + OTHER_DOCUMENT_CLOSER:
        return f"it shares {closer:.0%} of its phrases with {label}, {kept:.0%} with this document"
    if len(text) < MIN_KEPT_LENGTH * length:
        return f"it has only {len(text) / length:.0%} of the length of the version before it"
    return ""


def hold_back(institution_id: str, doc_label: str, content: bytes, content_type: str,
              url: str, sha: str, broken: bool = False) -> Path:
    """Keep a refused page: if it was the policy after all, it cannot be fetched again. The name
    carries the first day it was seen; the same text seen again is not kept twice."""
    folder = COMMITMENTS_DIR / "held-back" / ("broken" if broken else "")
    known = sorted(folder.glob(f"{institution_id}__{doc_label}__*__{sha[:12]}.*"))
    if known:
        return known[0]
    dest = folder / (f"{institution_id}__{doc_label}__{date.today().isoformat()}__{sha[:12]}"
                     f"{_ext_for(content_type, url)}")
    http.write_whole(dest, content)
    return dest


def held_back(institution_id: str, doc_label: str, broken: bool = False) -> list[Path]:
    """Pages that wait for a person's decision, oldest first."""
    folder = COMMITMENTS_DIR / "held-back" / ("broken" if broken else "")
    return sorted(p for p in folder.glob(f"{institution_id}__{doc_label}__*__*.*")
                  if p.name.rsplit("__", 2)[0] == f"{institution_id}__{doc_label}")


def _accepted(doc: dict, sha12: str) -> bool:
    """Did a person add this page's hash (its first 12 signs or all) to `accepted_captures`?"""
    return any(str(a).startswith(sha12) for a in doc.get("accepted_captures") or [])


# The day a version was demonstrably public, as YYYYMMDD.
_DAY_SQL = ("COALESCE(NULLIF(substr(wayback_timestamp,1,8),''), "
            "NULLIF(replace(public_by,'-',''),''), replace(substr(retrieval_date,1,10),'-',''))")


def record_accepted(conn: sqlite3.Connection, inst_id: str, doc: dict) -> int:
    """Store the held-back pages a person has accepted, under the days they were seen: from the first
    of them on, every sighting is gone through again in turn, and each change of wording, also back to
    an earlier one, counts from its day. Otherwise a wrong text passes for the policy in force."""
    label, done = doc["label"], COMMITMENTS_DIR / "held-back" / "accepted"
    waiting = [p for p in [*held_back(inst_id, label), *held_back(inst_id, label, broken=True)]
               if _accepted(doc, p.stem.rsplit("__", 1)[1])]
    if not waiting:
        return 0
    pages = {p.stem.rsplit("__", 1)[1]: p for p in [*done.glob(f"{inst_id}__{label}__*__*.*"), *waiting]
             if p.name.rsplit("__", 2)[0] == f"{inst_id}__{label}"}
    now = [p.stem.rsplit("__", 1)[1] for p in waiting]
    first = min(p.name.rsplit("__", 3)[2] for p in waiting)
    seen, stored = [], set()
    for day, outcome, detail in conn.execute(
            "SELECT substr(attempted_at, 1, 10), outcome, detail FROM capture_attempts WHERE institution_id=? AND "
            "doc_label=? ORDER BY id", (inst_id, label)):
        if outcome in ("unchanged", "new_version"):
            seen.append((day, ""))
            stored |= {day.replace("-", "")} if outcome == "new_version" else set()
        elif sha := next((s for s in pages if s in (detail or "")), ""):
            seen.append((day, sha))
    logged = set(seen)                           # a page can be older than the log of sightings
    seen = [f for sha, p in pages.items() if (f := (p.name.rsplit("__", 3)[2], sha)) not in logged] + seen
    # What the address showed on a day without a held-back page: the newest wording that was on file
    # by then. Not what came in later for an earlier day (a Wayback copy, or a page accepted just now
    # in a run that broke off).
    on_file = [r for r in conn.execute(
        f"SELECT {_DAY_SQL}, url, content_path, content_type, replace(substr(retrieval_date,1,10),'-',''), "
        "substr(COALESCE(NULLIF(text_sha256,''), sha256),1,12), wayback_timestamp != '' FROM commitments WHERE institution_id=? "
        "AND doc_label=? AND superseded=0 ORDER BY 1 DESC, id DESC", (inst_id, label)) if r[5] not in now or r[0] in stored]
    n, last = 0, None
    for day, sha in sorted((s for s in seen if s[0] >= first), key=lambda s: s[0]):
        if sha:
            url, path = doc["url"], pages[sha]
            kind = {".pdf": "application/pdf", ".html": "text/html", ".txt": "text/plain"}.get(path.suffix, "")
        else:
            row = next((r for r in on_file if r[0] <= (d := day.replace("-", "")) and (r[4] < d if r[6] else r[4] <= d)),
                       None)
            if row is None or not Path(row[2]).is_file():
                continue
            url, path, kind = row[1], Path(row[2]), row[3]
        if path != last:
            n += record_snapshot(conn, inst_id, label, url, path.read_bytes(), kind, retrieval_date=day,
                                 seen_that_day=True)
            last = path
    done.mkdir(exist_ok=True)                    # last: after a failure the next run does all of it again
    for path in waiting:
        path.replace(done / path.name)
        logger.info("%s/%s: the page of %s was accepted", inst_id, label, path.name.rsplit("__", 3)[2])
    return n


def same_as_neighbour(conn: sqlite3.Connection, institution_id: str, doc_label: str,
                      text_sha: str, day: str, earlier_only: bool = False) -> bool:
    """Does the version before or after `day` already say exactly this? Only the neighbours
    count: a policy that goes back to an earlier wording has changed again, and comparing
    with every version ever seen kept the withdrawn wording "in force"."""
    where = "FROM commitments WHERE institution_id=? AND doc_label=? AND superseded=0 AND"
    args = (institution_id, doc_label, day.replace("-", "")[:8])
    before = conn.execute(f"SELECT text_sha256 {where} {_DAY_SQL} <= ? "
                          f"ORDER BY {_DAY_SQL} DESC, id DESC LIMIT 1", args).fetchone()
    after = conn.execute(f"SELECT text_sha256 {where} {_DAY_SQL} > ? "
                         f"ORDER BY {_DAY_SQL}, id LIMIT 1", args).fetchone() if not earlier_only else None
    return any(r and r[0] == text_sha for r in (before, after))


def record_snapshot(conn: sqlite3.Connection, institution_id: str, doc_label: str,
                    url: str, content: bytes, content_type: str = "",
                    wayback_timestamp: str = "",
                    retrieval_date: str | None = None, seen_that_day: bool = False) -> bool:
    """Store one snapshot of a commitment document. Returns True if this is
    new content (a new version), False if already recorded. Whether the page IS the
    policy is decided before, by `not_the_policy`. `seen_that_day`: the wording counts from
    `retrieval_date` even if the next version on file says the same."""
    sha, text_sha = version_identity(content, content_type, url)
    if text_sha:
        # The same words as the version next to it in time = not a new version, whatever
        # the bytes say and wherever the copy came from (live or Wayback).
        exists = same_as_neighbour(conn, institution_id, doc_label, text_sha,
                                   wayback_timestamp or retrieval_date
                                   or date.today().isoformat(), seen_that_day)
    else:
        # Unreadable (scanned PDF, extraction failure): fall back to bytes.
        # Over-counting is recoverable; merging two real policies is not.
        exists = conn.execute(
            "SELECT 1 FROM commitments WHERE institution_id=? AND doc_label=? "
            "AND sha256=? AND wayback_timestamp=?",
            (institution_id, doc_label, sha, wayback_timestamp)).fetchone()
    ext = _ext_for(content_type, url)
    if exists:
        _save_lost_file(conn, institution_id, doc_label, sha, content, ext)
        return False

    stamp = wayback_timestamp or (retrieval_date or date.today().isoformat())
    dest = COMMITMENTS_DIR / institution_id / f"{doc_label}__{stamp}__{sha[:8]}{ext}"
    http.write_whole(dest, content)

    origin = origin_metadata(content, content_type, url)
    if not dating_is_consistent(origin["doc_created_at"], wayback_timestamp):
        # Not fatal, but it means the lineage is telling us something wrong.
        logger.warning("%s/%s: document authored %s but captured %s — dating "
                       "inconsistent, review before citing this version",
                       institution_id, doc_label, origin["doc_created_at"],
                       wayback_timestamp)
    conn.execute(
        "INSERT INTO commitments (institution_id, doc_label, url, retrieval_date, "
        "sha256, content_path, content_type, size_bytes, wayback_timestamp, "
        "text_sha256, doc_created_at, doc_modified_at, doc_producer, identity_sha256, "
        "identity_version) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (institution_id, doc_label, url, retrieval_date or date.today().isoformat(),
         sha, str(dest), content_type, len(content), wayback_timestamp, text_sha,
         origin["doc_created_at"], origin["doc_modified_at"], origin["doc_producer"],
         identity_hash_from_file(institution_id, doc_label, dest), IDENTITY_VERSION),
    )
    conn.commit()
    return True


def _save_lost_file(conn: sqlite3.Connection, institution_id: str, doc_label: str,
                    sha: str, content: bytes, ext: str) -> None:
    """The same bytes came back: if a row's own copy is gone (a lost file, or a ledger
    restored from a release, which carries no policy files), this is it."""
    for rid, path, stamp in conn.execute(
            "SELECT id, content_path, COALESCE(NULLIF(wayback_timestamp,''), retrieval_date) FROM "
            "commitments WHERE institution_id=? AND doc_label=? AND sha256=?",
            (institution_id, doc_label, sha)).fetchall():
        dest = Path(path) if path else (COMMITMENTS_DIR / institution_id
                                        / f"{doc_label}__{stamp}__{sha[:8]}{ext}")
        if path and dest.is_file():
            continue
        http.write_whole(dest, content)
        conn.execute("UPDATE commitments SET content_path=? WHERE id=?", (str(dest), rid))
        conn.commit()
        logger.info("%s/%s: a missing archive file was saved again", institution_id, doc_label)


def _accession_of(url: str) -> str:
    """'0001193125-26-163054' from an EDGAR archive URL ('' if it has none)."""
    m = re.search(r"/(\d{10})(\d{2})(\d{6})/", url or "")
    return "-".join(m.groups()) if m else ""


def declared_reprints() -> dict[tuple[str, str], list[dict]]:
    """{(institution, label): [reprint entries]} from config `sai_appendix.reprints`."""
    from .. import registry
    out = {}
    for iid, inst in registry.load().items():
        for doc in inst.get("commitments") or []:
            rp = (doc.get("sai_appendix") or {}).get("reprints")
            if rp:
                out[(iid, doc["label"])] = rp
    return out


def backfill_identity_hashes(conn: sqlite3.Connection, reprints: dict | None = None) -> int:
    """Derive commitments.identity_sha256 from the stored files. Deterministic and
    idempotent; it derives a column, it edits no fact. A row is (re)computed when its
    identity is empty, was made under an older normaliser (identity_version), or was a
    declared reprint that is no longer declared. Rows whose file is gone keep their
    stored hash (logged). Then every DECLARED REPRINT (config `reprints`, matched by
    accession; never deleted, ids kept) takes the identity of the preceding live
    capture of its label and records it in reprint_of. Returns rows changed."""
    from ..contradictions import IDENTITY_VERSION
    reprints = declared_reprints() if reprints is None else reprints
    declared = {(k[0], k[1], e["accession"]) for k, v in reprints.items() for e in v
                if e.get("same_as_previous") and e.get("accession")}
    changed, no_file = 0, []
    for row in conn.execute("SELECT id, institution_id, doc_label, url, content_path, "
                            "identity_sha256, identity_version, reprint_of FROM commitments"
                            ).fetchall():
        still = (row["institution_id"], row["doc_label"], _accession_of(row["url"])) in declared
        stale = (row["identity_sha256"] == "" or row["identity_version"] != IDENTITY_VERSION
                 or (row["reprint_of"] and not still))
        if not stale:
            continue
        path = Path(row["content_path"]) if row["content_path"] else None
        if path is None or not path.is_file():
            if row["identity_sha256"]:
                no_file.append(row["id"])
            continue
        h = identity_hash_from_file(row["institution_id"], row["doc_label"], path)
        conn.execute("UPDATE commitments SET identity_sha256=?, identity_version=?, "
                     "reprint_of=0 WHERE id=?", (h, IDENTITY_VERSION, row["id"]))
        changed += h != row["identity_sha256"] or bool(row["reprint_of"])
    if no_file:
        logger.warning("identity backfill: %d rows have no local file and keep their stored "
                       "hash (ids %s)", len(no_file), no_file)
    for row in conn.execute("SELECT id, institution_id, doc_label, url, identity_sha256, "
                            "reprint_of FROM commitments WHERE superseded=0 "
                            "ORDER BY public_by, id").fetchall():
        if (row["institution_id"], row["doc_label"], _accession_of(row["url"])) not in declared:
            continue
        prev = conn.execute(
            "SELECT id, identity_sha256 FROM commitments WHERE institution_id=? AND doc_label=? "
            "AND superseded=0 AND id!=? AND (public_by, id) < (SELECT public_by, id FROM "
            "commitments WHERE id=?) ORDER BY public_by DESC, id DESC LIMIT 1",
            (row["institution_id"], row["doc_label"], row["id"], row["id"])).fetchone()
        if prev is None or not prev["identity_sha256"]:
            logger.warning("reprint %s/%s %s has no readable previous edition; not grouped",
                           row["institution_id"], row["doc_label"], row["url"])
            continue
        if (prev["identity_sha256"], prev["id"]) != (row["identity_sha256"], row["reprint_of"]):
            conn.execute("UPDATE commitments SET identity_sha256=?, reprint_of=? WHERE id=?",
                         (prev["identity_sha256"], prev["id"], row["id"]))
            changed += 1
    conn.commit()
    return changed


def backfill_text_hashes(conn: sqlite3.Connection) -> int:
    """Give every already-archived snapshot its text hash. Returns rows filled.

    Without this the dedupe added 2026-08-26 compares each new capture against
    a history of empty hashes, so the first capture of every CDN-served page
    would still land as a phantom version. Idempotent; safe to call on every
    run. Never rewrites an existing hash and never deletes a row — the
    duplicates already on file stay as provenance of what we fetched, and the
    honest version count is COUNT(DISTINCT text_sha256)."""
    todo = conn.execute(
        "SELECT id, content_path, content_type, url FROM commitments "
        "WHERE text_sha256 = ''").fetchall()
    filled = 0
    for row in todo:
        path = Path(row["content_path"] if isinstance(row, sqlite3.Row) else row[1])
        if not path.exists():
            continue
        try:
            content = path.read_bytes()
        except OSError as exc:
            logger.warning("backfill: cannot read %s: %s", path, exc)
            continue
        _raw, text_sha = version_identity(
            content,
            row["content_type"] if isinstance(row, sqlite3.Row) else row[2],
            row["url"] if isinstance(row, sqlite3.Row) else row[3],
            quiet=True)                   # a re-try of an archived row: it warned when captured
        if not text_sha:
            continue                      # unreadable: stays on byte identity
        conn.execute("UPDATE commitments SET text_sha256=? WHERE id=?",
                     (text_sha, row["id"] if isinstance(row, sqlite3.Row) else row[0]))
        filled += 1
    # Origin metadata for everything captured before this existed, and a re-read
    # of any row still holding a placeholder date from before the epoch rule.
    for row in conn.execute(
            "SELECT id, content_path, content_type, url, wayback_timestamp, "
            f"{_PLACEHOLDER_DATE_SQL} AS placeholder "
            "FROM commitments WHERE (doc_created_at = '' AND doc_producer = '') "
            f"OR {_PLACEHOLDER_DATE_SQL}"
    ).fetchall():
        path = Path(row["content_path"])
        if not path.exists():
            continue
        try:
            origin = origin_metadata(path.read_bytes(), row["content_type"], row["url"])
        except OSError:
            continue
        if not any(origin.values()) and not row["placeholder"]:
            continue
        if not dating_is_consistent(origin["doc_created_at"], row["wayback_timestamp"]):
            logger.warning("commitment %s: authored %s, captured %s — dating "
                           "inconsistent", row["id"], origin["doc_created_at"],
                           row["wayback_timestamp"])
        conn.execute("UPDATE commitments SET doc_created_at=?, doc_modified_at=?, "
                     "doc_producer=? WHERE id=?",
                     (origin["doc_created_at"], origin["doc_modified_at"],
                      origin["doc_producer"], row["id"]))
    conn.commit()
    return filled


def log_attempt(conn: sqlite3.Connection, institution_id: str, doc_label: str,
                url: str, outcome: str, detail: str = "") -> None:
    """Record that a live capture was attempted, and how it ended.

    A policy that has not changed writes no `commitments` row, so without this
    a page confirmed unchanged today and a page that has been failing for five
    months look the same to `glasshouse doctor`. Called only after the network
    call has returned, and committed at once: no lock is held across a wait."""
    conn.execute(
        "INSERT INTO capture_attempts (institution_id, doc_label, url, attempted_at, "
        "outcome, detail) VALUES (?,?,?,?,?,?)",
        (institution_id, doc_label, url,
         # Local time with its offset: the date part must agree with
         # commitments.retrieval_date (date.today()), which the doctor compares it to.
         datetime.now().astimezone().isoformat(timespec="seconds"), outcome, detail[:300]))
    conn.commit()


def _failed(conn: sqlite3.Connection, doc: dict, inst_id: str, label: str, url: str,
            detail: str, message: str, outcome: str = "failed") -> int:
    """Record a failed capture. A failure the config already documents (an honest
    client refused, `access: blocked`; a definitive 404, `access: gone`) is logged at
    INFO: it is not news, and repeating it daily buries a NEW rotted URL. Anything
    else warns. Returns the number of unexpected failures (0 or 1). The rule is the
    doctor's own (`doctor.apply_access`), so the two never disagree."""
    from ..doctor import apply_access
    log_attempt(conn, inst_id, label, url, outcome, detail)
    excused, why = apply_access(doc, False, detail, "error")
    if excused:
        logger.info("%s/%s: %s", inst_id, label, why)
        return 0
    logger.warning("%s", message)
    return 1


def _new_wording(conn: sqlite3.Connection, inst_id: str, label: str) -> bool:
    """Whether the snapshot just recorded carries policy wording (identity hash, the
    one released versions are built on) that no earlier snapshot of the label had.
    An empty identity (unreadable document) counts as new: over-announcing is
    recoverable, hiding a real change is not."""
    rows = conn.execute("SELECT id, identity_sha256 FROM commitments WHERE institution_id=? "
                        "AND doc_label=? ORDER BY id DESC", (inst_id, label)).fetchall()
    if not rows or not rows[0][1]:
        return True
    return all(r[1] != rows[0][1] for r in rows[1:])


def fetch_live(conn: sqlite3.Connection, institutions: dict[str, dict]) -> dict[str, int]:
    """Fetch the current version of every configured commitment document.

    Returns {inst/label: 1 if new version else 0} for the documents captured;
    a document whose capture failed is absent from it, warned about in the
    log, and recorded as a failed attempt for the doctor to find."""
    backfill_text_hashes(conn)   # history must be comparable before we compare
    backfill_identity_hashes(conn)
    new_versions: dict[str, int] = {}
    failed = 0
    for inst_id, inst in institutions.items():
        for doc in inst.get("commitments", []):
            if doc.get("sai_appendix"):
                continue   # no URL of its own: ingest.sai_appendix reads it from EDGAR
            key = f"{inst_id}/{doc['label']}"
            try:
                accepted = record_accepted(conn, inst_id, doc)
                new_versions[key] = max(_capture(conn, inst_id, doc), int(accepted > 0))
            except _NotCaptured as exc:
                failed += _failed(conn, doc, inst_id, doc["label"], doc["url"], str(exc),
                                  f"{key} {exc} — not captured", exc.outcome)
            except Exception as exc:      # one document must not cost the others their day
                conn.rollback()
                failed += _failed(conn, doc, inst_id, doc["label"], doc["url"],
                                  f"could not be read or stored: {http.fault(exc)}", f"{key}: {http.fault(exc)}")
    if failed:
        logger.warning("%d tracked policy page(s) were NOT captured today; an uncaptured "
                       "day cannot be back-filled — run `glasshouse doctor`", failed)
    return new_versions


class _NotCaptured(Exception):
    def __init__(self, why: str, outcome: str = "failed"):
        super().__init__(why)
        self.outcome = outcome


def _capture(conn: sqlite3.Connection, inst_id: str, doc: dict) -> int:
    """Fetch one document. 1 = new wording, 0 = the same as before; _NotCaptured says why not."""
    label, url = doc["label"], doc["url"]
    for _ in range(2):
        try:
            resp = http.get(url, timeout=60)
        except Exception as exc:
            raise _NotCaptured(f"fetch failed: {http.fault(exc)}") from exc
        ctype = resp.headers.get("Content-Type", "")
        short = breaks_off(resp.content, ctype, url, resp.headers.get("Content-Length"))
        if not short:                 # else one honest retry: usually it is transient
            break
    # Soft-404 guard: a .pdf URL answering with HTML is an error page with status 200
    # (observed live: Vanguard, 2026-06-11).
    if url.lower().split("?")[0].endswith(".pdf") and "html" in ctype.lower():
        short = short or ".pdf URL returned HTML (soft 404)"
    why = short or not_the_policy(conn, inst_id, label, resp.content, ctype, url)
    # The text's own hash where there is text: a page with a new token in it every time
    # never has the same bytes twice, and could not be accepted.
    raw, text = version_identity(resp.content, ctype, url, quiet=True)
    sha = text or raw
    accepted = _accepted(doc, raw[:12]) or bool(text) and _accepted(doc, text[:12])
    if why and not accepted:
        bad = bool(short) or looks_like_error_page(resp.content, ctype)
        kept = hold_back(inst_id, label, resp.content, ctype, url, sha, bad)
        raise _NotCaptured(f"{why}; kept as {kept.name}; if it is the policy, add {sha[:12]} to "
                           "accepted_captures", "failed" if bad else "needs_review")
    is_new = record_snapshot(conn, inst_id, label, url, resp.content, ctype)
    log_attempt(conn, inst_id, label, url, "new_version" if is_new else "unchanged")
    if is_new and not _new_wording(conn, inst_id, label):
        # The page changed but the policy's own words did not (menus, banners): stored as a
        # capture, but the dataset ships no new version, so it is not announced as one.
        logger.info("%s/%s: new capture, same policy wording (page around it changed)", inst_id, label)
        return 0
    logger.info("%s/%s: %s", inst_id, label, "NEW VERSION" if is_new else "unchanged")
    return int(is_new)


def wayback_history(url: str, limit: int = 50) -> list[dict]:
    """Historical snapshots of a URL from the Wayback CDX API, deduplicated
    by content digest (one entry per distinct version)."""
    rows = http.get_json(CDX_URL, params={
        "url": url, "output": "json", "fl": "timestamp,digest,statuscode,mimetype",
        "filter": "statuscode:200", "collapse": "digest", "limit": limit,
    }, timeout=60)
    if not rows or len(rows) < 2:
        return []
    header, entries = rows[0], rows[1:]
    return [dict(zip(header, r)) for r in entries]


def _wayback_one(conn: sqlite3.Connection, inst_id: str, label: str, url: str,
                 max_versions: int) -> int:
    """Archive the distinct Wayback versions of one address; returns new count."""
    n_new = 0
    try:
        history = wayback_history(url, limit=max_versions)
    except Exception as exc:
        logger.warning("%s/%s wayback history failed: %s", inst_id, label, exc)
        return 0
    if len(history) >= max_versions:
        logger.warning("%s/%s: the archive may hold more than the %d copies read here; newer ones may be "
                       "missing", inst_id, label, max_versions)
    for snap in history:
        ts = snap["timestamp"]
        raw_url = f"https://web.archive.org/web/{ts}id_/{url}"
        try:
            resp = http.get(raw_url, timeout=120)
        except Exception as exc:
            logger.warning("wayback %s@%s fetch failed: %s", label, ts, exc)
            continue
        # Wayback serves some large PDFs cut at 1 MiB; a stub is not a version of the policy.
        if short := breaks_off(resp.content, snap.get("mimetype", ""), url):
            logger.warning("wayback %s@%s: %s - skipped", label, ts, short)
            continue
        why = not_the_policy(conn, inst_id, label, resp.content, snap.get("mimetype", ""), url,
                             ts[:8])
        if why:
            logger.warning("wayback %s@%s: does not look like the policy (%s) - skipped",
                           label, ts, why)
            continue
        if record_snapshot(conn, inst_id, label, url, resp.content,
                           snap.get("mimetype", ""), wayback_timestamp=ts,
                           retrieval_date=date.today().isoformat()):
            n_new += 1
            logger.info("%s/%s: archived wayback version %s", inst_id, label, ts)
    return n_new


def fetch_wayback(conn: sqlite3.Connection, institutions: dict[str, dict],
                  max_versions: int = 10) -> int:
    """Ingest distinct historical versions of every configured commitment doc.

    Uses the `id_` raw-content endpoint so we archive the institution's own
    bytes, not the Wayback chrome around them.
    """
    n_new = 0
    for inst_id, inst in institutions.items():
        for doc in inst.get("commitments", []):
            if doc.get("sai_appendix"):
                continue   # not a web page: there is no Wayback history to walk
            label = doc["label"]
            # The current address first, then any earlier addresses the
            # publisher used (`former_urls`); same label, so one lineage.
            for url in [doc["url"], *doc.get("former_urls", [])]:
                n_new += _wayback_one(conn, inst_id, label, url, max_versions)
    return n_new


def purge_error_pages(conn: sqlite3.Connection) -> int:
    """Remove already-ingested commitment rows whose stored content is an
    error page (retroactive fix for snapshots taken before the ingestion
    guard existed). Marks the row superseded (excluded everywhere) and keeps
    the file and the row: ids are never reused, so a published commitment id can
    never point at other text. Returns count."""
    purged = 0
    accepted = {p.name.rsplit("__", 1)[1].split(".")[0]
                for p in (COMMITMENTS_DIR / "held-back/accepted").glob("*__*")}      # a person has decided
    for r in conn.execute("SELECT id, content_path, content_type, sha256, text_sha256 FROM commitments "
                          "WHERE superseded=0").fetchall():
        p = Path(r["content_path"])
        if not p.exists() or accepted & {r["sha256"][:12], (r["text_sha256"] or "")[:12]}:
            continue
        content = p.read_bytes()
        # A truncated PDF (no %%EOF in its tail) is a failed capture, never a version.
        if looks_like_error_page(content, r["content_type"] or "") or pdf_looks_truncated(content):
            conn.execute("UPDATE commitments SET superseded=1 WHERE id = ?", (r["id"],))
            purged += 1
    conn.commit()
    return purged


def policy_edits(conn: sqlite3.Connection) -> list[dict]:
    """Documents with more than one distinct content version — each a
    potential silent-policy-edit finding (diff the content_paths)."""
    rows = conn.execute(
        """SELECT institution_id, doc_label, COUNT(DISTINCT sha256) AS versions,
                  MIN(COALESCE(NULLIF(wayback_timestamp,''), retrieval_date)) AS first_seen,
                  MAX(COALESCE(NULLIF(wayback_timestamp,''), retrieval_date)) AS last_seen
           FROM commitments WHERE superseded=0
           GROUP BY institution_id, doc_label
           HAVING COUNT(DISTINCT sha256) > 1
           ORDER BY versions DESC"""
    ).fetchall()
    out = []
    for r in rows:
        versions = conn.execute(
            "SELECT sha256, content_path, retrieval_date, wayback_timestamp "
            "FROM commitments WHERE institution_id=? AND doc_label=? AND superseded=0 "
            "GROUP BY sha256 ORDER BY COALESCE(NULLIF(wayback_timestamp,''), retrieval_date)",
            (r["institution_id"], r["doc_label"]),
        ).fetchall()
        out.append({
            "institution_id": r["institution_id"],
            "doc_label": r["doc_label"],
            "n_versions": r["versions"],
            "first_seen": r["first_seen"],
            "last_seen": r["last_seen"],
            "versions": [dict(v) for v in versions],
        })
    return out
