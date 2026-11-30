"""One-page review sheet for a desk draft.

    python -m glasshouse.desk_sheet data/desk/<slug>.json [--prev <older>.json] --out sheet.html
    python -m glasshouse.desk_sheet --all [--out-dir data/desk/sheets]

The sheet is a reading aid for the human reviewer: the key claims, where to
check each one by hand, what changed since the previous version, the draft's
own limits. It never re-runs verify (slow); "last verified" is read from the
report file verify wrote beside the draft. Every URL shown comes from the draft
itself or from the engine index / ledger rows the claim points at; nothing is
constructed. LEAD material, not for publication.
"""

from __future__ import annotations

import argparse
import html
import json
import re
import sqlite3
from pathlib import Path

from .http import DATA_DIR

DESK_DIR = DATA_DIR / "desk"
FOOTER = "LEAD — unpublished; human review required before any use"
_MARK = re.compile(r"\[(c\d+)\]")
_VER = re.compile(r"^(?P<base>.+?)(?:-v(?P<n>\d+))?$")
_URL = re.compile(r"https?://[^\s\"'<>)\]]+")

# Tokens copied from site.py (kept in sync by hand; site.py is not imported).
CSS = """
:root{--bg:#eff3f2;--panel:#fdfefe;--ink:#0d1f26;--muted:#5b6e74;--line:#d7e0df;
--edge:#c3d2d0;--accent:#2547d0;--accent-soft:#e7ecfb;--for:#1e7a5a;--against:#bc3f2e;
--hold:#9a6a00;--hold-bg:#f6ecd4;
--display:'Avenir Next Condensed','HelveticaNeue-CondensedBold','Arial Narrow','Roboto Condensed',ui-sans-serif,sans-serif;
--serif:'Iowan Old Style',Palatino,'Palatino Linotype',Georgia,serif;
--mono:ui-monospace,'SF Mono',Menlo,Consolas,monospace}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.5 var(--serif)}
main{max-width:52rem;margin:0 auto;padding:1.2rem 1.4rem}
a{color:var(--accent);word-break:break-all}
.wordmark{font:600 .9rem/1 var(--display);letter-spacing:.34em;text-transform:uppercase}
.stamp{display:inline-block;font:700 .68rem var(--mono);letter-spacing:.14em;text-transform:uppercase;
border:1.5px solid var(--hold);color:var(--hold);padding:.1rem .45rem;border-radius:3px;
transform:rotate(-1.5deg);margin-left:.6rem}
h1{font:700 1.45rem/1.15 var(--display);margin:.7rem 0 .4rem}
h2{font:700 .72rem var(--mono);letter-spacing:.14em;text-transform:uppercase;color:var(--accent);
border-bottom:1px solid var(--edge);padding-bottom:.15rem;margin:1.1rem 0 .4rem}
.meta{font:.74rem var(--mono);color:var(--muted)}
.claim{border:1px solid var(--edge);background:var(--panel);border-radius:6px;padding:.4rem .6rem;
margin:.3rem 0;break-inside:avoid}
.claim .id{font:700 .72rem var(--mono);color:var(--accent)}
.claim .src{font-size:.82rem;color:var(--muted);margin-top:.15rem}
.claim q{display:block;font-style:italic;margin:.15rem 0}
.stale{font:700 .7rem var(--mono);color:var(--against);border:1px solid var(--against);padding:0 .3rem;border-radius:3px}
.kc{margin:.2rem 0}
code{font:.76rem var(--mono)}
.none{color:var(--hold)}
.chg td{font:.78rem var(--mono);padding:.1rem .6rem .1rem 0;vertical-align:top}
.old{color:var(--against)} .new{color:var(--for)}
ul{margin:.2rem 0;padding-left:1.2rem}
footer{margin-top:1.4rem;border:1.5px dashed var(--hold);background:var(--hold-bg);padding:.5rem .8rem;
font:700 .74rem var(--mono);letter-spacing:.08em;text-transform:uppercase}
@media print{body{background:#fff;font-size:11pt}main{padding:0;max-width:none}
a{color:#000}.claim{background:#fff}}
@page{margin:14mm}
"""


def _e(s) -> str:
    return html.escape("" if s is None else str(s))


def version_of(path: Path) -> tuple[str, int]:
    m = _VER.match(Path(path).stem)
    return m["base"], int(m["n"] or 1)


def current_drafts(desk_dir: Path = DESK_DIR) -> dict[str, Path]:
    """Highest -vN per slug among top-level drafts (superseded/ is a subdir, so skipped)."""
    best: dict[str, tuple[int, Path]] = {}
    for f in Path(desk_dir).glob("*.json"):
        if f.name.endswith((".report.json", ".pre-keyed-paths.json")):
            continue
        base, n = version_of(f)
        if base not in best or n > best[base][0]:
            best[base] = (n, f)
    return {b: p for b, (n, p) in sorted(best.items())}


def previous_draft(path: Path) -> Path | None:
    base, n = version_of(path)
    older = [(version_of(f)[1], f) for f in Path(path).parent.glob("*.json")
             if not f.name.endswith((".report.json", ".pre-keyed-paths.json"))
             and version_of(f)[0] == base and version_of(f)[1] < n]
    return max(older)[1] if older else None


def key_claim_ids(draft: dict) -> list[str]:
    """The draft's own marking first; else claims cited in headline/standfirst/first paragraphs."""
    ids = list(draft.get("headline_claims") or [])
    ids += _MARK.findall(draft.get("headline", "")) + _MARK.findall(draft.get("standfirst", ""))
    if not ids:
        for para in (draft.get("body") or "").split("\n\n")[:2]:
            ids += _MARK.findall(para)
    known = {c["id"] for c in draft.get("claims", [])}
    seen: list[str] = []
    for i in ids:
        if i in known and i not in seen:
            seen.append(i)
    return seen


def _sources(check: dict, claim: dict, db: sqlite3.Connection | None) -> tuple[list[tuple[str, str]], str]:
    """(label, url) pairs and a quoted sentence, from the draft or the index rows it names."""
    links: list[tuple[str, str]] = []
    quote = ""
    for u in _URL.findall(json.dumps(claim, ensure_ascii=False)):
        links.append(("in draft", u))
    kind = check.get("type")
    if kind in ("quote", "absent"):
        quote = check.get("text", "")
    if db is not None:
        try:
            if kind in ("quote", "absent"):
                r = db.execute("SELECT url, wayback_url, doc_label, captured FROM policy_versions "
                               "WHERE commitment_id=?", (int(check["commitment_id"]),)).fetchone()
                if r:
                    if r[0]:
                        links.append((f"policy archive, {r[2]} captured {r[3]}", r[0]))
                    if r[1]:
                        links.append(("Wayback copy", r[1]))
            elif kind in ("proposal", "director"):
                tbl, col = (("proposals", "proposal_id") if kind == "proposal"
                            else ("director_votes", "director_id"))
                r = db.execute(f"SELECT source_url FROM {tbl} WHERE {col}=?",
                               (int(check[col]),)).fetchone()
                if r and r[0]:
                    links.append(("SEC filing", r[0]))
        except (sqlite3.Error, KeyError, ValueError):
            pass
    out, seen = [], set()
    for lab, u in links:
        if u not in seen:
            seen.add(u)
            out.append((lab, u))
    return out, quote


_DATEISH = re.compile(r"\b\d{4}-\d\d-\d\d\b|\b(?:19|20)\d\d\b")
MAX_KEY = 12


def stale_label_numbers(c: dict) -> list[str]:
    """Numbers in a stat label that the verified value does not match (dates/years ignored)."""
    ch = c.get("check", {})
    eq = ch.get("equals")
    if ch.get("type") != "stat" or isinstance(eq, bool) or not isinstance(eq, int | float):
        return []
    nums = re.findall(r"\d[\d,]*(?:\.\d+)?", _DATEISH.sub(" ", c.get("text", "")))
    want = {str(eq), f"{eq:,}"}
    if not nums or any(n in want for n in nums):
        return []
    return nums


def ask_command(check: dict) -> str:
    args = " ".join(f"{k}={v}" for k, v in (check.get("args") or {}).items())
    return f"glasshouse ask {check.get('tool')} {args}".rstrip()


def _label_html(c: dict) -> str:
    ch = c.get("check", {})
    what = _e(c.get("text", ""))
    if ch.get("type") == "stat":
        what += f' — <b>record: {_e(ch.get("equals"))}</b>'
        stale = stale_label_numbers(c)
        if stale:
            what += (f' <span class="stale">label is out of date: says {_e(", ".join(stale))}, '
                     f'record says {_e(ch.get("equals"))}</span>')
    elif ch.get("type") == "absent":
        what += " (wording is absent from this version)"
    return what


def _claim_html(c: dict, db) -> str:
    ch = c.get("check", {})
    kind = ch.get("type", "?")
    links, quote = _sources(ch, c, db)
    what = _label_html(c)
    parts = [f'<span class="id">{_e(c["id"])} · {_e(kind)}</span> {what}']
    if quote:
        parts.append(f"<q>{_e(quote)}</q>")
    if links:
        parts.append('<div class="src">' + " · ".join(
            f'{_e(lab)}: <a href="{_e(u)}">{_e(u)}</a>' for lab, u in links) + "</div>")
    elif kind == "stat":
        parts.append(f'<div class="src">reproduce: <code>{_e(ask_command(ch))}</code></div>')
    else:
        parts.append('<div class="src none">no direct link on file</div>')
    return '<div class="claim">' + "".join(parts) + "</div>"


def _ckey(c: dict) -> str:
    ch = dict(c.get("check", {}))
    ch.pop("equals", None)
    return json.dumps(ch, sort_keys=True, ensure_ascii=False)


def diff_claims(new: dict, old: dict) -> dict:
    """Claims matched by what they check (not by id: ids renumber). changed = value differs."""
    o = {_ckey(c): c for c in old.get("claims", [])}
    n = {_ckey(c): c for c in new.get("claims", [])}
    changed = [(c, o[k]["check"].get("equals"), c["check"].get("equals"))
               for k, c in n.items() if k in o and "equals" in c.get("check", {})
               and o[k]["check"].get("equals") != c["check"].get("equals")]
    return {"changed": changed, "added": len(n.keys() - o.keys()), "removed": len(o.keys() - n.keys())}


def _verified_line(path: Path | None) -> str:
    if path is None:
        return ""
    rep = Path(path).with_suffix(".report.json")
    if not rep.exists():
        return "not verified (no report on file)"
    try:
        r = json.loads(rep.read_text())
    except ValueError:
        return "not verified (report unreadable)"
    state = "all checks passed" if r.get("verified") else "NOT verified: problems on file"
    return f"last verified {str(r.get('checked_at', '?'))[:10]} ({state})"


def render(draft: dict, *, prev: dict | None = None, path: Path | None = None,
           engine_db: Path | None = None) -> str:
    db = None
    edb = Path(engine_db) if engine_db else DATA_DIR / "engine.db"
    if edb.exists():
        db = sqlite3.connect(f"file:{edb}?mode=ro", uri=True)
    try:
        by_id = {c["id"]: c for c in draft.get("claims", [])}
        all_keys = [by_id[i] for i in key_claim_ids(draft)]
        keys = all_keys[:MAX_KEY]
        sec = [f"<h2>What this draft claims ({len(keys)} key claims of {len(by_id)})</h2>"]
        sec += [f'<div class="kc"><span class="id">{_e(c["id"])}</span> {_label_html(c)}</div>'
                for c in keys]
        if len(by_id) > len(keys):
            sec.append(f'<p class="meta">{len(by_id) - len(keys)} more checked claims: see the draft</p>')
        sec.append("<h2>Check by hand</h2>")
        sec += [_claim_html(c, db) for c in keys]
    finally:
        if db is not None:
            db.close()
    if prev is not None:
        d = diff_claims(draft, prev)
        sec.append(f"<h2>What changed since {_e(prev.get('slug', 'the previous version'))}</h2>")
        if d["changed"]:
            sec.append('<table class="chg">' + "".join(
                f'<tr><td>{_e(c["id"])}</td><td>{_e(c.get("text", ""))}</td>'
                f'<td><span class="old">{_e(a)}</span> → <span class="new">{_e(b)}</span></td></tr>'
                for c, a, b in d["changed"]) + "</table>")
        else:
            sec.append("<p>No claim changed value.</p>")
        sec.append(f'<p class="meta">{d["added"]} claim(s) added, {d["removed"]} removed.</p>')
    sec.append("<h2>Limits</h2><ul>" + "".join(
        f"<li>{_e(x)}</li>" for x in draft.get("limitations", [])) + "</ul>")
    ver = _verified_line(path)
    return (f'<!doctype html><html lang="en"><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>Review sheet: {_e(draft.get("slug"))}</title><style>{CSS}</style><main>'
            f'<div class="wordmark">Glasshouse <span class="stamp">Lead</span></div>'
            f'<h1>{_e(draft.get("headline"))}</h1>'
            f'<p>{_e(draft.get("standfirst"))}</p>'
            f'<p class="meta">{_e(draft.get("slug"))}' + (f' · {_e(ver)}' if ver else "") + '</p>'
            + "".join(sec) + f"<footer>{_e(FOOTER)}</footer></main></html>")


def build(path: Path, out: Path, prev: Path | None = None, engine_db: Path | None = None) -> Path:
    path = Path(path)
    draft = json.loads(path.read_text())
    if prev is None:
        prev = previous_draft(path)
    pdraft = json.loads(Path(prev).read_text()) if prev else None
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render(draft, prev=pdraft, path=path, engine_db=engine_db))
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("draft", nargs="?")
    ap.add_argument("--prev")
    ap.add_argument("--out")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--desk-dir", default=str(DESK_DIR))
    ap.add_argument("--out-dir")
    ap.add_argument("--engine-db")
    a = ap.parse_args(argv)
    edb = Path(a.engine_db) if a.engine_db else None
    if a.all:
        out_dir = Path(a.out_dir or a.out or Path(a.desk_dir) / "sheets")
        for base, p in current_drafts(Path(a.desk_dir)).items():
            print(build(p, out_dir / f"{base}.html", engine_db=edb))
        return 0
    if not (a.draft and a.out):
        ap.error("need a draft and --out, or --all")
    print(build(Path(a.draft), Path(a.out), Path(a.prev) if a.prev else None, edb))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
