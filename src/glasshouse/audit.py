"""Measured accuracy of the published votes: sample shipped lines, re-check them against SEC.

    python -m glasshouse.audit sample  --n 400 --seed 1 --out data/audit/<date>/
    python -m glasshouse.audit check   --dir data/audit/<date>/
    python -m glasshouse.audit summary --dir data/audit/<date>/

READ-ONLY on the ledger (opened mode=ro). Writes only under the audit directory, or where `summary --docs`
says (the owner copies the page to docs/ACCURACY.md).

Sampling method (uniform, no 49M-row scan into Python). The FRAME of a stratum is every vote
row that ships, using the release's own predicate (publish.PUBLIC_TABLES["votes"]: is_duplicate = 0,
promoted-parser rows only, a non-empty how_voted) plus the stratum test (XML = legacy_format IS
NULL; legacy = legacy_format IS NOT NULL). One SQL aggregate gives frame size and min/max id.
Then rowid rejection sampling: draw ids uniformly from [min, max] with random.Random(seed), keep
those that are in the frame (checked by SQL, not in Python), until n distinct are kept. Each frame
row is equally likely to be proposed on every draw, so the kept set is a uniform draw without
replacement; gaps in the id space only cost extra draws. Same seed + same ledger = same sample.

The XML check uses its own small parser (stdlib xml.etree), deliberately not importing
glasshouse.ingest: a parser bug shared by ingest and audit would otherwise hide itself.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import random
import re
import sqlite3
import sys
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from datetime import date
from html.parser import HTMLParser
from pathlib import Path

from .ledger import DB_PATH, non_legacy_vote_sql
from .publish import PUBLIC_TABLES

STRATA = ("xml", "legacy")
SAMPLE_COLS = ["stratum", "seed", "frame_size", "vote_id", "accession", "source_url", "cik",
               "issuer_name", "cusip", "meeting_date", "vote_description", "vote_series",
               "how_voted", "shares_voted", "management_recommendation", "legacy_format",
               "proposal_number"]
VERDICTS = {"CORRECT", "INCORRECT", "UNSUPPORTED", "UNCHECKED"}      # what a reviewer may write into labels.csv
CATCH_ALL_KEYS = {None, "", "unlabelled", "UNDATED", "UNRESOLVED", "EXTERNAL"}


# ── sampling ────────────────────────────────────────────────────────────────

def shipped_sql() -> str:
    """The release filter for votes, reused verbatim (publish.PUBLIC_TABLES)."""
    return PUBLIC_TABLES["votes"].removeprefix("WHERE ").strip()


def _stratum_sql(stratum: str) -> str:
    if stratum not in STRATA:
        raise ValueError(f"unknown stratum {stratum!r}")
    test = "legacy_format IS NULL" if stratum == "xml" else "legacy_format IS NOT NULL"
    return f"({shipped_sql()}) AND {test}"


def open_ro(path: Path | str = DB_PATH) -> sqlite3.Connection:
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def _draw_ids(conn, cond: str, n: int, rng: random.Random, lo: int, hi: int,
              frame: int) -> list[int]:
    """n distinct ids from the frame, uniform, by rejection (see module docstring)."""
    kept: list[int] = []
    seen: set[int] = set()
    while len(kept) < n:
        batch = [rng.randint(lo, hi) for _ in range(max(200, 3 * (n - len(kept))))]
        batch = list(dict.fromkeys(i for i in batch if i not in seen))
        seen.update(batch)
        for i in range(0, len(batch), 500):
            part = batch[i:i + 500]
            ok = {r[0] for r in conn.execute(
                f"SELECT id FROM votes WHERE id IN ({','.join('?' * len(part))}) AND {cond}",
                part)}
            kept.extend(x for x in part if x in ok)       # batch order = draw order
        kept = kept[:n] if len(kept) >= n else kept
    return kept


def sample_stratum(conn, stratum: str, n: int, seed: int) -> tuple[list[dict], int]:
    """(rows, frame_size). Takes the whole frame when it holds no more than n rows."""
    cond = _stratum_sql(stratum)
    frame, lo, hi = conn.execute(
        f"SELECT COUNT(*), MIN(id), MAX(id) FROM votes WHERE {cond}").fetchone()
    if not frame:
        return [], 0
    if n >= frame:
        ids = [r[0] for r in conn.execute(f"SELECT id FROM votes WHERE {cond} ORDER BY id")]
    else:
        ids = _draw_ids(conn, cond, n, random.Random(f"{seed}:{stratum}"), lo, hi, frame)
    rows = []
    for vid in ids:
        r = conn.execute(
            "SELECT v.*, f.source_url AS source_url, f.cik AS cik FROM votes v "
            "LEFT JOIN filings f ON f.accession = v.accession WHERE v.id = ?", (vid,)).fetchone()
        rows.append(dict(r))
    return rows, frame


def _label_evidence(institutions: dict, iid: str, cik: str, series, key: str, md) -> dict:
    """What the registry cites for this (registrant, series, key): source, adviser, note, window."""
    from . import engine
    cik = engine._norm_cik(cik)
    for e in institutions.get(iid, {}).get("npx_ciks") or []:
        if engine._norm_cik(e.get("cik")) != cik:
            continue
        r = engine.normalize_rules(e)
        sid = (series or "").strip().upper()
        rules = [("series " + s, k, lo, hi) for s, lst in r["series"].items()
                 for k, lo, hi in lst if s == sid]
        rules += [("history", k, lo, hi) for k, lo, hi in r["history"]]
        if r["default"]:
            rules.append(("default", r["default"], None, None))
        win = next(((w, lo, hi) for w, k, lo, hi in rules if k == key
                    and (lo is None or (md or "") >= lo) and (hi is None or (md or "") <= hi)),
                   ("", None, None))
        return {"rule": win[0], "window_from": win[1] or "", "window_until": win[2] or "",
                "adviser": e.get("adviser") or "", "adviser_source": e.get("adviser_source") or "",
                "adviser_verified": e.get("adviser_verified") or "",
                "evidence_note": e.get("voting_note") or ""}
    return {}


def sample_labels(conn, n: int, seed: int, institutions: dict | None = None,
                  max_rounds: int = 400) -> tuple[list[dict], int]:
    """Uniform sample of shipped lines whose adviser_key is a real (non catch-all) key, by the same
    rejection scheme: uniform shipped lines in institutions the engine splits by adviser, resolved
    with engine.resolve_key exactly as the release does; catch-all keys are rejected."""
    from . import engine, registry, release
    institutions = registry.load() if institutions is None else institutions
    rules, split, _shared = release.adviser_context(conn, institutions)
    if not split:
        return [], 0
    lo, hi = conn.execute("SELECT MIN(id), MAX(id) FROM votes").fetchone()   # rowid bounds, instant
    rng = random.Random(f"{seed}:labels")
    out: list[dict] = []
    seen: set[int] = set()
    from .ledger import iso_meeting_date
    iso = iso_meeting_date("v.meeting_date")
    for _ in range(max_rounds):
        batch = [i for i in (rng.randint(lo, hi) for _ in range(4000)) if i not in seen]
        seen.update(batch)
        for i in range(0, len(batch), 500):
            part = batch[i:i + 500]
            for r in conn.execute(
                    f"SELECT v.id, v.vote_series, v.meeting_date, {iso} AS md, v.issuer_name, v.cusip, v.isin, "
                    "f.institution_id AS iid, f.cik AS cik, f.accession AS accession, "
                    "f.source_url AS source_url FROM votes v JOIN filings f "
                    f"ON f.accession = v.accession WHERE v.id IN ({','.join('?' * len(part))}) "
                    f"AND v.is_duplicate = 0 AND {non_legacy_vote_sql('v')} "
                    "AND IFNULL(v.how_voted,'') != ''", part):
                if r["iid"] not in split or len(out) >= n:
                    continue
                key = engine.resolve_key(rules.get(r["iid"], {}).get(engine._norm_cik(r["cik"])),
                                         r["vote_series"], r["md"], r["cusip"], r["isin"])
                if key in CATCH_ALL_KEYS:
                    continue
                out.append({"vote_id": r["id"], "institution": r["iid"], "cik": r["cik"],
                            "vote_series": r["vote_series"] or "", "meeting_date": r["meeting_date"],
                            "issuer_name": r["issuer_name"], "accession": r["accession"],
                            "filing_url": r["source_url"], "adviser_key": key,
                            **_label_evidence(institutions, r["iid"], r["cik"], r["vote_series"],
                                              key, r["md"]),
                            "verdict": "", "reviewer_note": ""})
        if len(out) >= n:
            break
    return out[:n], len(seen)


def cmd_sample(a) -> None:
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    conn = open_ro(a.db)
    rows_out, meta = [], {"seed": a.seed, "ledger": str(a.db), "strata": {}}
    for stratum, n in (("xml", a.n), ("legacy", a.n_legacy)):
        rows, frame = sample_stratum(conn, stratum, n, a.seed)
        meta["strata"][stratum] = {"frame_size": frame, "n": len(rows)}
        for r in rows:
            rows_out.append({**r, "stratum": stratum, "seed": a.seed, "frame_size": frame,
                             "vote_id": r["id"]})
    with open(out / "sample.csv", "w", newline="") as fh:
        w = csv.DictWriter(fh, SAMPLE_COLS, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows_out)
    labels, _ = sample_labels(conn, a.n_labels, a.seed)
    meta["labels"] = len(labels)
    if labels:
        with open(out / "labels.csv", "w", newline="") as fh:
            w = csv.DictWriter(fh, list(labels[0]))
            w.writeheader()
            w.writerows(labels)
    (out / "meta.json").write_text(json.dumps(meta, indent=2))
    print(json.dumps(meta))


# ── independent XML matcher (stdlib only; shares no code with glasshouse.ingest) ─────────

def _t(s) -> str:
    return re.sub(r"\s+", " ", s or "").strip().casefold()


def _date(s) -> str:
    m = re.fullmatch(r"\s*(\d{1,2})/(\d{1,2})/(\d{2,4})\s*", s or "")
    if not m:
        return _t(s)
    y = int(m[3]) + (2000 if len(m[3]) == 2 else 0)
    return f"{y:04d}-{int(m[1]):02d}-{int(m[2]):02d}"


def _num(s):
    try:
        return float(str(s).replace(",", "").strip()) if str(s).strip() != "" else 0.0
    except ValueError:
        return None


def _name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def iter_records(xml_path: Path):
    """(table_fields, record_fields) for every voteRecord; one pass, constant memory."""
    for _ev, table in ET.iterparse(str(xml_path), events=("end",)):
        if _name(table.tag) != "proxyTable":
            continue
        base = {_name(c.tag): (c.text or "") for c in table if len(c) == 0}
        for rec in table.iter():
            if _name(rec.tag) == "voteRecord":
                yield base, {_name(c.tag): (c.text or "") for c in rec}
        table.clear()


COMPARED = ("cusip", "meeting_date", "vote_description", "how_voted", "shares_voted",
            "management_recommendation", "vote_series")
KEY_FIELDS = ("cusip", "meeting_date", "vote_description", "how_voted", "shares_voted")


def _diffs(line: dict, base: dict, rec: dict) -> list[str]:
    x = {"cusip": _t(base.get("cusip")), "meeting_date": _date(base.get("meetingDate")),
         "vote_description": _t(base.get("voteDescription")), "how_voted": _t(rec.get("howVoted")),
         "shares_voted": _num(rec.get("sharesVoted")),
         "management_recommendation": _t(rec.get("managementRecommendation")),
         "vote_series": _t(base.get("voteSeries"))}
    ledger_v = {"cusip": _t(line.get("cusip")), "meeting_date": _date(line.get("meeting_date")),
                "vote_description": _t(line.get("vote_description")),
                "how_voted": _t(line.get("how_voted")), "shares_voted": _num(line.get("shares_voted")),
                "management_recommendation": _t(line.get("management_recommendation")),
                "vote_series": _t(line.get("vote_series"))}
    bad = []
    for f in COMPARED:
        a, b = ledger_v[f], x[f]
        same = (a is not None and b is not None and abs(a - b) < 1e-6) if f == "shares_voted" else a == b
        if not same:
            bad.append(f)
    return bad


def check_xml(xml_path: Path, lines: list[dict]) -> dict[int, tuple[str, list[str]]]:
    """{line id: ('MATCH', []) | ('MISMATCH', [fields]) | ('NOT_FOUND', [])} for lines of ONE filing.
    A record is a candidate when at least 3 of the 5 key fields agree (so a single altered field
    is reported as a MISMATCH, not as a missing line); the best candidate decides."""
    best: dict[int, tuple[int, list[str]] | None] = {ln["id"]: None for ln in lines}
    for base, rec in iter_records(xml_path):
        for ln in lines:
            d = _diffs(ln, base, rec)
            agree = sum(f not in d for f in KEY_FIELDS)
            if agree < 3:
                continue
            cur = best[ln["id"]]
            if cur is None or len(d) < len(cur[1]):
                best[ln["id"]] = (agree, d)
    return {i: ("NOT_FOUND", []) if v is None else (("MATCH", []) if not v[1] else ("MISMATCH", v[1]))
            for i, v in best.items()}


# ── weaker legacy check ──────────────────────────────────────────────────────

class _Text(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts: list[str] = []

    def handle_data(self, data):
        self.parts.append(data)


def plain_text(raw: str) -> str:
    p = _Text()
    p.feed(raw)
    return re.sub(r"\s+", " ", " ".join(p.parts))


# Say-on-pay frequency: stored normalised ('1 YEAR'), printed in words ('One Year').
_FREQ_WORDS = {"1 year": ("one year",), "2 years": ("two years",), "3 years": ("three years",)}


def check_legacy_text(text: str, line: dict, window: int = 6000) -> tuple[str, list[str]]:
    """WEAKER check: the issuer name occurs in the filing text and the vote word appears within
    `window` characters after one occurrence (the meeting's block). It does not verify shares,
    description or recommendation."""
    low = text.casefold()
    name = _t(line.get("issuer_name"))
    if not name:
        return "NOT_FOUND", []
    word = _t(line.get("how_voted"))
    words = [re.escape(word)] + [re.escape(w) for w in _FREQ_WORDS.get(word, ())]
    pat = re.compile(rf"\b(?:{'|'.join(words)})\b")
    pos, found = low.find(name), False
    if pos < 0:
        return "NOT_FOUND", []
    while pos >= 0:
        found = True
        if pat.search(low[pos:pos + window]):
            return "MATCH", []
        pos = low.find(name, pos + len(name))
    return ("MISMATCH", ["how_voted"]) if found else ("NOT_FOUND", [])


# ── check command ────────────────────────────────────────────────────────────

def _exhibits(directory_url: str, legacy: bool) -> list[str]:
    from . import http
    items = http.get_json(f"{directory_url}/index.json").get("directory", {}).get("item", [])
    names = [i.get("name", "") for i in items]
    ext = (".htm", ".html", ".txt") if legacy else (".xml",)
    return [f"{directory_url}/{n}" for n in names if n.lower().endswith(ext)
            and "primary_doc" not in n.lower() and "xslform" not in n.lower()
            and not re.fullmatch(r"\d{10}-\d{2}-\d{6}\.txt", n)]


def cmd_check(a) -> None:
    from . import http
    d = Path(a.dir)
    rows = list(csv.DictReader(open(d / "sample.csv", newline="")))
    by_filing: dict[tuple, list[dict]] = defaultdict(list)
    for r in rows:
        r["id"] = int(r["vote_id"])
        by_filing[(r["stratum"], r["source_url"])].append(r)
    results = []
    for (stratum, url), lines in by_filing.items():
        legacy = stratum == "legacy"
        res = {ln["id"]: ("NOT_FOUND", []) for ln in lines}
        try:
            for ex in _exhibits(url, legacy):
                dest = http.CACHE_DIR / "audit" / url.rsplit("/", 1)[-1] / ex.rsplit("/", 1)[-1]
                http.download(ex, dest)
                if legacy:
                    text = plain_text(dest.read_text(errors="replace"))
                    for ln in lines:
                        if res[ln["id"]][0] != "MATCH":
                            res[ln["id"]] = check_legacy_text(text, ln)
                else:
                    for i, v in check_xml(dest, lines).items():
                        if res[i][0] != "MATCH" and (v[0] != "NOT_FOUND" or res[i][0] == "NOT_FOUND"):
                            res[i] = v
        except Exception as exc:                        # unreachable filing: reported, not guessed
            for ln in lines:
                res[ln["id"]] = ("UNCHECKED", [f"fetch_error:{type(exc).__name__}"])
        for ln in lines:
            st, fields = res[ln["id"]]
            results.append({"vote_id": ln["id"], "stratum": stratum, "status": st,
                            "fields": ";".join(fields), "url": url,
                            "strength": "weaker (issuer name + vote word in text)" if legacy else "full"})
    with open(d / "results.csv", "w", newline="") as fh:
        w = csv.DictWriter(fh, ["vote_id", "stratum", "status", "fields", "url", "strength"])
        w.writeheader()
        w.writerows(results)
    count = Counter(r["status"] for r in results)
    print(f"checked {len(results)} lines: {dict(count)}")
    # The yearly run stops here, before a release is built from lines that contradict their filing.
    if count["MISMATCH"] or count["NOT_FOUND"]:
        raise SystemExit(f"{count['MISMATCH'] + count['NOT_FOUND']} sampled lines do not match their filing: read "
                         f"{d / 'results.csv'} and find the rule that is wrong")
    if not results:
        raise SystemExit("the sample is empty: nothing was checked")
    for stratum in sorted({r["stratum"] for r in results}):
        rs = [r["status"] == "UNCHECKED" for r in results if r["stratum"] == stratum]
        if sum(rs) > 0.05 * len(rs):
            raise SystemExit(f"{sum(rs)} of {len(rs)} {stratum} lines could not be checked: run the check again")


# ── exact interval + summary ─────────────────────────────────────────────────

def _binom_cdf(k: int, n: int, p: float) -> float:
    """P(X <= k), X ~ Binomial(n, p), summed in log space."""
    if p <= 0:
        return 1.0
    if p >= 1:
        return 1.0 if k >= n else 0.0
    lp, lq = math.log(p), math.log1p(-p)
    terms = [math.lgamma(n + 1) - math.lgamma(i + 1) - math.lgamma(n - i + 1) + i * lp + (n - i) * lq
             for i in range(k + 1)]
    m = max(terms)
    return min(1.0, math.exp(m) * sum(math.exp(t - m) for t in terms))


def clopper_pearson_upper(k: int, n: int, conf: float = 0.95) -> float:
    """Exact two-sided Clopper-Pearson upper bound: p solving P(X <= k | p) = (1 - conf) / 2."""
    if n <= 0:
        raise ValueError("n must be positive")
    if k >= n:
        return 1.0
    alpha2 = (1 - conf) / 2
    lo, hi = k / n, 1.0
    for _ in range(100):
        mid = (lo + hi) / 2
        if _binom_cdf(k, n, mid) > alpha2:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def build_summary(d: Path) -> dict:
    meta = json.loads((d / "meta.json").read_text())
    res = list(csv.DictReader(open(d / "results.csv", newline="")))
    out = {"seed": meta["seed"], "strata": {},
           "sizes": {**{k: v.get("n", 0) for k, v in meta.get("strata", {}).items()},
                     "labels": meta.get("labels", 0)}}
    for stratum in STRATA:
        all_rs = [r for r in res if r["stratum"] == stratum]
        rs = [r for r in all_rs if r["status"] != "UNCHECKED"]   # failed download: no evidence
        if not all_rs:
            continue
        mism = sum(r["status"] == "MISMATCH" for r in rs)
        nf = sum(r["status"] == "NOT_FOUND" for r in rs)
        err = mism + nf          # a shipped line not found in its cited filing counts as an error
        out["strata"][stratum] = {
            "frame_size": meta["strata"][stratum]["frame_size"], "checked": len(rs),
            "match": len(rs) - err, "mismatch": mism, "not_found": nf, "errors": err,
            "unchecked": len(all_rs) - len(rs),
            "error_rate": err / len(rs) if rs else None,
            "upper_95": clopper_pearson_upper(err, len(rs)) if rs else None,
            "check": "full field comparison" if stratum == "xml" else
                     "weaker: issuer name and vote word present in the filing text"}
    lp = d / "labels.csv"
    if lp.exists():
        verdicts = [r["verdict"].strip().upper() for r in csv.DictReader(open(lp, newline=""))
                    if r["verdict"].strip()]
        if odd := sorted(set(verdicts) - VERDICTS):
            raise SystemExit(f"{lp}: a verdict is one of {', '.join(sorted(VERDICTS))}, not {odd[0][:40]!r}")
        judged = [v for v in verdicts if v != "UNCHECKED"]   # no evidence read: not in denominator
        wrong = sum(v == "INCORRECT" for v in judged)
        unsup = sum(v == "UNSUPPORTED" for v in judged)     # evidence silent: never a pass
        if judged:
            out["strata"]["attribution"] = {
                "checked": len(judged), "errors": wrong, "unsupported": unsup,
                "unchecked": len(verdicts) - len(judged), "error_rate": wrong / len(judged),
                "upper_95": clopper_pearson_upper(wrong, len(judged)),
                "upper_95_strict": clopper_pearson_upper(wrong + unsup, len(judged)),
                "check": "a reviewer (a person or an AI agent) judged the cited evidence"}
    return out


def _pct(x: float) -> str:
    return f"{100 * x:.2f}%"


def _attribution_note(s: dict) -> str:
    a = s["strata"].get("attribution")
    if not a:
        return ""
    return (f"Adviser attribution: of {a['checked']} labels judged, {a['errors']} were contradicted "
            f"by the evidence and {a.get('unsupported', 0)} could not be proven either way. Counting "
            f"those as wrong too, the 95% upper bound is {_pct(a.get('upper_95_strict', a['upper_95']))}."
            "\n\n")


def render_accuracy(s: dict, dir_name: str) -> str:
    rows = "\n".join(
        f"| {k} | {v.get('frame_size', 'n/a'):,} | {v['checked']} | {v['errors']} | "
        f"{_pct(v['error_rate'])} | {_pct(v['upper_95'])} |" if isinstance(v.get("frame_size"), int)
        else f"| {k} | n/a | {v['checked']} | {v['errors']} | {_pct(v['error_rate'])} | "
             f"{_pct(v['upper_95'])} |" for k, v in s["strata"].items())
    sz = s.get("sizes", {})
    judged = s["strata"].get("attribution", {}).get("checked", 0)
    labels_sentence = (
        f"Separately, {sz['labels']} adviser attributions (\"this line belongs to adviser group X\") were sampled; "
        + (f"for {judged} of the {sz['labels']} a reviewer (a person or an AI agent) judged the evidence the registry cites." if judged else
           "nobody has judged them, so nothing is claimed about their accuracy.")
        if sz.get("labels") else
        "Adviser attributions (which voting adviser a line belongs to) were not sampled in this run.")
    return f"""# Measured accuracy of the published votes

Release {s.get("release") or "not named"}. Generated by `python -m glasshouse.audit summary` from `{dir_name}`.

## What was sampled

Random lines of the shipped `votes` table (duplicates and quarantined rows excluded, by the
release's own filter). Two groups: lines read from SEC XML N-PX filings, and lines read from the
2022-23 text filings. Each sampled line was re-checked against the SEC filing it cites.
{labels_sentence}

## Results

| group | lines shipped | checked | errors | error rate | 95% upper bound |
|---|---|---|---|---|---|
{rows}

An error is a line whose fields differ from the filing (MISMATCH) or that cannot be found in its
cited filing (NOT_FOUND). The upper bound is the exact Clopper-Pearson 95% interval limit (two-sided):
with 0 errors in 400 lines it is about 0.92%, so even a clean sample cannot rule out errors below
that rate.

{_attribution_note(s)}## How the lines were checked

- XML lines: a separate small parser (not the ingest code) finds the matching record in the filing
  and compares CUSIP, meeting date, vote description, how voted, shares voted, management
  recommendation and fund series.
- 2022-23 text lines: a weaker check only. The issuer name must appear in the filing text and the
  vote word near it. This does not verify shares, wording or recommendation, so its bound says less.

## Limits

- The sample measures lines against the SEC filing, not whether the filing is right.
- Only the shipped votes table is covered, not holdings, enforcement rows or the derived tables.
- A rate is measured for the whole frame, not for any one institution.
- Reviewer judgements on adviser attribution are subjective where the evidence is a sentence.

## Reproduce

```
.venv/bin/python -m glasshouse.audit sample --n {sz.get('xml', 400)} --n-legacy {sz.get('legacy', 100)} --n-labels {sz.get('labels', 0)} --seed {s['seed']} --out {dir_name}
.venv/bin/python -m glasshouse.audit check --dir {dir_name}
.venv/bin/python -m glasshouse.audit summary --dir {dir_name}
```

Same seed on the same ledger gives the same sample.
"""


def cmd_summary(a) -> None:
    d = Path(a.dir)
    s = {**build_summary(d), "release": a.release}
    (d / "summary.json").write_text(json.dumps(s, indent=2))
    docs = Path(a.docs) if a.docs else d / "ACCURACY.md"
    docs.write_text(render_accuracy(s, str(d).rstrip("/") + "/"))
    print(json.dumps(s, indent=2))


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(prog="glasshouse.audit")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("sample")
    s.add_argument("--n", type=int, default=400)
    s.add_argument("--n-legacy", type=int, default=100)
    s.add_argument("--n-labels", type=int, default=100)
    s.add_argument("--seed", type=int, required=True)
    s.add_argument("--out", default=f"data/audit/{date.today().isoformat()}/")
    s.add_argument("--db", default=str(DB_PATH))
    c = sub.add_parser("check")
    c.add_argument("--dir", required=True)
    m = sub.add_parser("summary")
    m.add_argument("--dir", required=True)
    m.add_argument("--release", default="", help="the version whose votes were sampled")
    m.add_argument("--docs", default="", help="where to write the page (default: in the audit's folder)")
    a = ap.parse_args(argv)
    {"sample": cmd_sample, "check": cmd_check, "summary": cmd_summary}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
