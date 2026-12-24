"""Policy text and proposal themes: what counts as the same policy wording, and which
shareholder proposals belong to a theme.

Two things live here because every other module must agree on them:
  - version identity: the readable text of an archived policy, normalised, so that menu or
    beacon changes on a page never look like a changed policy;
  - THEMES and `proposal_is_oppositional`: which proposals name a theme, and which of those
    ask to ROLL IT BACK (voting against one of those is not a vote against the theme).

Theme matching is lexical. Nothing here says that a manager broke a promise.
"""

from __future__ import annotations

import hashlib
import logging
import re
import sqlite3
from pathlib import Path

from .http import write_whole

logger = logging.getLogger(__name__)

# Themes: commitment-side patterns (in policy language) and proposal-side
# patterns (in N-PX voteDescription text). Both must hit to form a candidate.
THEMES: dict[str, dict[str, list[str]]] = {
    "anti-corruption": {
        "commitment": [r"anti-?corruption", r"anti-?bribery", r"business ethics"],
        "proposal": [r"anti-?corruption", r"bribery", r"ethics report"],
    },
    "human-rights": {
        "commitment": [r"human rights"],
        "proposal": [r"human rights", r"forced labou?r", r"child labou?r"],
    },
    "climate": {
        "commitment": [r"climate", r"net.?zero", r"greenhouse gas", r"\bGHG\b"],
        "proposal": [r"climate", r"greenhouse gas", r"\bGHG\b", r"emissions? (?:reduction|target|report)",
                     r"paris agreement"],
    },
    "lobbying-disclosure": {
        "commitment": [r"lobbying", r"political (?:spending|contributions|activit)"],
        "proposal": [r"lobbying", r"political (?:spending|contributions|expenditures)"],
    },
    "board-diversity": {
        "commitment": [r"board diversity", r"diverse board", r"diversity.{0,40}board"],
        # Only what is about who sits on the board. Civil-rights audits and "DEI" reports are
        # about the workforce or the business, and were most of this theme until 2026-12.
        "proposal": [r"\bboard\s+(?:of\s+directors['’]?\s+)?(?:(?:skills?|gender|racial|ethnic|and|&)\s+)*diversity\b",
                     r"\bboard\s+matrix\b", r"\bdiversity\s+(?:of|on)\s+(?:the\s+)?(?:company['’]s\s+)?board\b",
                     r"\bdiversity\s+policy\s+for\s+(?:\w+\s+)?board\b"],
    },
    # Environmental beyond climate. Patterns are specific (no bare "water"/"nature"
    # that would match unrelated text) so an AGAINST vote is a real say-vs-do gap.
    "nature": {
        "commitment": [r"deforestation", r"biodiversity", r"natural capital",
                       r"nature[\s-]related", r"water (?:risk|stewardship|security)"],
        "proposal": [r"deforestation", r"biodiversity", r"natural capital",
                     r"nature[\s-]related", r"water (?:risk|stewardship|security)",
                     r"single[\s-]use plastic", r"plastic pollution"],
    },
    # Worker treatment (distinct from human-rights' forced/child-labour focus).
    # Commitment side is broadened to how managers actually phrase it in
    # stewardship policy ("human capital", "workforce"), not just union terms.
    "labor-rights": {
        "commitment": [r"labou?r rights", r"freedom of association", r"collective bargaining",
                       r"living wage", r"worker (?:safety|health)", r"human capital",
                       r"workforce", r"fair (?:labou?r|treatment)"],
        "proposal": [r"freedom of association", r"collective bargaining", r"living wage",
                     r"paid sick leave", r"worker (?:safety|health)", r"workplace safety"],
    },
}

def extract_text(pdf_path: Path) -> str:
    """Plain text of a commitment PDF (best-effort; pypdf). Cached as a
    sibling .txt so policy diffs and quote lookups are cheap."""
    # Cache suffix is versioned: every .txt written before 2026-08-26 holds
    # RAW HTML for html sources (25,479 chars of BNY page source for 2,851
    # chars of policy), which the commitment scorer then read as prose.
    txt_path = pdf_path.with_suffix(pdf_path.suffix + ".v2.txt")
    sha_path = pdf_path.with_suffix(pdf_path.suffix + ".v2.sha256")
    src_sha = hashlib.sha256(pdf_path.read_bytes()).hexdigest()
    # The marker names the source AND the text: a text cut by a full disk or altered since is
    # made anew. (A marker without the second hash, from before 2026-12-24, does not vouch.)
    try:
        kept = txt_path.read_bytes()
        if sha_path.read_text().split() == [src_sha, hashlib.sha256(kept).hexdigest()]:
            return kept.decode()
    except (OSError, UnicodeDecodeError):
        pass
    if pdf_path.suffix.lower() in (".html", ".htm", ".xhtml"):
        from .ingest.commitments import html_to_text
        text = html_to_text(pdf_path.read_text(errors="replace"))
    elif pdf_path.suffix.lower() == ".txt":
        text = pdf_path.read_text(errors="replace")
    else:
        from pypdf import PdfReader
        try:
            reader = PdfReader(str(pdf_path))
            text = "\n".join((page.extract_text() or "") for page in reader.pages)
        except Exception as exc:
            logger.warning("text extraction failed for %s: %s", pdf_path.name, exc)
            # Remember the failure. A corrupt PDF (T. Rowe Price's 2023 capture
            # is truncated) is otherwise re-parsed on every call, which took a
            # detector pass from ~26s past ten minutes.
            text = ""
    try:
        data = text.encode(errors="replace")
        write_whole(txt_path, data)
        write_whole(sha_path, f"{src_sha} {hashlib.sha256(data).hexdigest()}".encode())
    except OSError as exc:                       # read-only archive: still usable
        logger.warning("could not cache extracted text for %s: %s", pdf_path.name, exc)
    return text


def bound_body(text: str, body: dict | None) -> str | None:
    """The policy body of a capture: from the start of the first `start` match to
    the end of the first `end` match after it, whitespace-normalised. No `body`
    spec returns the text unchanged. None means UNREADABLE: a marker did not
    match, so the span cannot be known. Never the full page in its place (page
    navigation is not policy; a menu change would otherwise be a phantom version)."""
    if not body:
        return text
    t = re.sub(r"\s+", " ", text or "").strip()
    start = re.search(body["start"], t)
    if not start:
        return None
    end = re.compile(body["end"]).search(t, start.start())
    if not end:
        return None
    return t[start.start():end.end()]


# Spacing around a trademark sign never changes meaning ("Investments®" vs
# "Investments ®", or a superscript marker that survived extraction).
_TM = re.compile(r"\s*(?:\{sup\}|<sup>)?\s*([\u00ae\u2122\u00a9])(?:\s*(?:\{/sup\}|</sup>))?",
                 re.IGNORECASE)
# Typography never changes meaning: curly vs straight quotes, em/en dashes vs a spaced
# hyphen, and "15 %" vs "15%". Bump IDENTITY_VERSION whenever identity_text changes so
# the backfill recomputes every stored identity.
IDENTITY_VERSION = 3
_QUOTES = str.maketrans({"\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"'})
_DASH = re.compile(r"\s*[\u2013\u2014]\s*|\s-\s")
_PCT = re.compile(r"(\d) %")
# Layout, not wording (v3): a soft hyphen and the space after it, and the space a line
# break leaves after a hyphen inside a word ("pay-for- performance", "N- PX").
_SOFT_HYPHEN = re.compile("\u00ad\\s*")
_BROKEN_HYPHEN = re.compile(r"(?<=[A-Za-z0-9])-\s+(?=[A-Za-z])")
_MIN_IDENTITY_CHARS = 200      # below this, extraction is untrustworthy: identity is the bytes


def identity_text(text: str) -> str:
    """The text a policy version's identity is made of: whitespace-normalised, with
    no whitespace before a trademark sign or a percent sign, typographic quotes as
    ASCII, every dash (em, en, spaced hyphen) as " - ", no soft hyphens, and no space
    after a hyphen inside a word (a line break)."""
    t = _SOFT_HYPHEN.sub("", text or "")
    t = _TM.sub(r"\1", re.sub(r"\s+", " ", t).strip())
    t = _DASH.sub(" - ", t.translate(_QUOTES))
    t = _BROKEN_HYPHEN.sub("-", t)
    return _PCT.sub(r"\1%", t)


def identity_hash(text: str) -> str:
    """SHA-256 of the identity text, or '' when the text is empty or too short to
    trust (an unreadable capture never shares an identity)."""
    t = identity_text(text)
    return hashlib.sha256(t.encode()).hexdigest() if len(t) >= _MIN_IDENTITY_CHARS else ""


_AUTO = object()


def identity_hash_from_file(institution_id: str, doc_label: str, path: Path,
                            spec=_AUTO) -> str:
    """The identity hash of a stored capture ('' if unreadable): the text bounded by
    the label's `body` spec (unreadable if its markers miss)."""
    if spec is _AUTO:
        spec = body_spec(institution_id, doc_label)
    text = extract_text(path)
    if spec:
        text = (bound_body(text, spec) if text else None) or ""
    return identity_hash(text)


def commitment_identity(institution_id: str, doc_label: str, content_path: str,
                        identity_sha256: str, sha256: str, spec=_AUTO) -> str:
    """THE version identity of an archived capture, shared by the engine, release,
    site, dataset, newsroom and timeline: the persisted `identity_sha256` first;
    only if that is empty AND a local file exists, computed from the file. Never
    the raw bytes and never the whole-page ledger text hash: a capture with
    neither is 'unreadable:<sha>' (its own row, never merged, never a readable
    version) and is logged."""
    if identity_sha256:
        return "text:" + identity_sha256
    path = Path(content_path) if content_path else None
    if path is not None and path.is_file():
        h = identity_hash_from_file(institution_id, doc_label, path, spec)
        if h:
            return "text:" + h
    logger.warning("%s/%s capture %s: no identity hash and no readable local text; "
                   "treated as unreadable", institution_id, doc_label, sha256[:12])
    return "unreadable:" + sha256


def distinct_versions(conn, where: str = "1=1", params: tuple = (),
                      newest_first: bool = False) -> list[tuple[str, sqlite3.Row]]:
    """(identity, first row) per distinct policy version among live commitments,
    in id order (or newest first)."""
    out, seen = [], set()
    order = "DESC" if newest_first else "ASC"
    for r in conn.execute(f"SELECT * FROM commitments WHERE superseded=0 AND ({where}) "
                          f"ORDER BY id {order}", params):
        ident = commitment_identity(r["institution_id"], r["doc_label"], r["content_path"],
                                    r["identity_sha256"], r["sha256"])
        if ident not in seen:
            seen.add(ident)
            out.append((ident, r))
    return out


_BODY_SPECS: dict | None = None


def body_spec(institution_id: str, doc_label: str) -> dict | None:
    """The `body` key of a commitment label in config/institutions.yaml, if any."""
    global _BODY_SPECS
    if _BODY_SPECS is None:
        from . import registry
        reg = registry.load()      # a failed load must raise, never fall back to whole pages
        _BODY_SPECS = {(i, c["label"]): c["body"] for i, inst in reg.items()
                       for c in (inst.get("commitments") or []) if c.get("label") and c.get("body")}
    return _BODY_SPECS.get((institution_id, doc_label))


# ── polarity (added 2026-06-15) ──
# The engine flags "voted AGAINST a theme proposal." But AGAINST is only a
# contradiction when the proposal ADVANCES the theme. Half of one live batch
# were false positives: voting AGAINST an anti-DEI proposal DEFENDS diversity;
# a "case by case" policy can't be contradicted by one vote. Precision beats
# recall — when these fire, drop the candidate rather than risk a backwards
# (defamatory) accusation.

# Oppositional verb aimed at the theme's OWN program (anti-theme), not at a
# harm the theme opposes — "cease DEI efforts" (anti) vs "end forced labour"
# (pro). Requires a theme-program noun, so harms like forced labour/corruption
# don't trip it.
_ANTI_THEME = re.compile(
    r"\b(cease|stop|end|eliminate|abolish|repeal|reverse|terminate|rescind|"
    r"reconsider|revisit|revis\w*|reevaluat\w*|reassess\w*|scale\s*back|"
    r"wind\s*down|phase\s*out|roll\s*back)\b[^.]{0,30}?"
    r"\b(dei|d\.e\.i|diversity|equity|inclusion|esg|climate|net[\s-]?zero|"
    r"sustainability|emissions[\s-]?reduction|affirmative\s+action)\b"
    # These verbs give a goal up whatever it is called ("Suspend Greenhouse Gas Targets"); the
    # ones above do not ("phase out greenhouse gases" asks for more).
    r"|\b(withdraw\w*|discontinu\w*|suspend\w*|abandon\w*|halt|pause)\b[^.]{0,40}?"
    r"\b(dei|diversity|equity|inclusion|esg|climate|net[\s-]?zero|paris|sustainab\w*|"
    r"greenhouse|ghg|carbon|emissions?|lobbying|human\s+rights|biodiversity)\b",
    re.IGNORECASE)

# Known anti-ESG / anti-DEI shareholder-proposal genres: a counter-report, or
# a "risks/costs of [theme] to returns/beneficiaries" framing, or anti-DEI
# discrimination framing. Voting AGAINST these is consistent with a pro-theme
# policy.
_ANTI_GENRE = re.compile(
    r"alternative\s+(?!emissions?\s+reporting\b)\w*\s*report|"      # Amazon 2024: emissions, counted fully
    r"\b(risks?|costs?|harms?|burden|impact)\b[^.]{0,40}\b((?<!asset\s)retirement|pension|"
    r"beneficiar|shareholder\s+returns?|fiduciary)\b|"
    # The anti-ESG "risks OF the program" genre: "risks of (maintaining) DEI",
    # "DEI and related risks". The PROGRAM is framed as the risk (anti) — vs
    # "risks related to biodiversity/climate LOSS" (the harm), which is pro and
    # must keep counting, so this is scoped to DEI/diversity-equity/affirmative
    # action only, never to environmental nouns.
    r"\brisks?\b[^.]{0,30}\b(?:d\.?e\.?i\.?|diversity[,\s]+equity|affirmative\s+action|"
    r"maintaining\s+(?:dei|diversity))\b|"
    r"\b(?:d\.?e\.?i\.?|diversity[,\s]+equity)\b[^.]{0,20}\brelated\s+risks?\b|"
    r"\bmerit[\s-]?based\b|\bviewpoint\s+discrimination\b|"
    r"\breverse\s+discrimination\b|\bracial\s+discrimination\b|"
    # The 2024-25 anti-DEI "executive pay" campaign (e.g. the National Legal
    # and Policy Center's proposals to ELIMINATE DEI goals from executive pay).
    # The N-PX title can't distinguish 'eliminate DEI pay goals' (anti) from
    # 'link pay to DEI' (pro), so this whole class is polarity-AMBIGUOUS and is
    # excluded from gap-scoring — voting it down is not evidence of a gap.
    r"\b(?:d\.?e\.?i\.?|diversity[,\s]+equity[,\s]+(?:and\s+)?inclusion)\b[^.]{0,40}"
    r"\bexecutive\s+(?:pay|compensation|comp\b|incentive)|"
    r"\bexecutive\s+(?:pay|compensation|comp\b|incentive)[^.]{0,40}"
    r"\b(?:d\.?e\.?i\.?|diversity[,\s]+equity)\b|"
    # "report on the effectiveness of DEI" — ambiguous (accountability vs. a
    # skeptic's framing that DEI is ineffective); excluded for the same reason.
    r"\beffectiveness\s+of\s+(?:its\s+|the\s+)?(?:d\.?e\.?i\.?|diversity[,\s]+equity)",
    re.IGNORECASE)

def proposal_is_oppositional(text: str) -> bool:
    """True if the proposal works AGAINST the theme (so voting it down is
    consistent, not hypocritical)."""
    return bool(_ANTI_THEME.search(text) or _ANTI_GENRE.search(text))

