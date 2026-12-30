"""Static, zero-install explorer of a published release.

    python -m glasshouse.explorer --release data/releases/v<DATE> \
        --out data/_site/explore

A release carries a DOI on the page only if it is, byte for byte, the one that was published:
config/published_releases.yaml holds the hash of its MANIFEST. `--draft` builds a page of
anything else, marked as unpublished and without a DOI.

Copies the small release parquet files into ``--out`` and writes one
``index.html`` that queries them in the browser with DuckDB-WASM. No server
code: any static host works. The page runs only code served beside it: the
DuckDB module is a committed bundle (scripts/vendor_duckdb.sh), its worker and
.wasm files come from the npm tarball, and the reader for parquet files, which
DuckDB would otherwise fetch from its makers' server while the visitor waits, is
served beside them; all are pinned by checksum. A Content-Security-Policy, which
the worker inherits because it is started from a blob, enforces that. Every
number on the page comes from a query over the shipped files; nothing is
hard-coded. The big files (votes, director_decisions) are never shipped.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
import re
import shutil
import sys
import tarfile
import urllib.request
from html import escape as html_escape
from pathlib import Path

import yaml

from .http import DATA_DIR, write_whole

DUCKDB_WASM_VERSION = "1.29.0"
# npm's published integrity for @duckdb/duckdb-wasm@1.29.0 (registry dist.integrity).
DUCKDB_WASM_SHA512 = ("sha512-8Zq7vafQuIz9gklC/9375KE38UlkaS2n8+yvG+/JK7irm3DjwYNJHL4x"
                      "fplIj0bSHFIg6we5XhWYFqtE/vO3+Q==")
DUCKDB_WASM_TARBALL = ("https://registry.npmjs.org/@duckdb/duckdb-wasm/-/"
                       f"duckdb-wasm-{DUCKDB_WASM_VERSION}.tgz")
# Served from <out>/vendor/: the two bundles selectBundle() chooses between.
VENDOR_FILES = ("duckdb-mvp.wasm", "duckdb-eh.wasm",
                "duckdb-browser-mvp.worker.js", "duckdb-browser-eh.worker.js")
VENDORED_BUNDLE = Path(__file__).resolve().parent / "vendor" / "duckdb-browser.mjs"
VENDORED_BUNDLE_SHA256 = "5dc806421608c47afd397fbab8f23af1b2c97f462ecdc6804d787ea64850b687"
# DuckDB loads its parquet reader at run time from <repository>/<version>/<platform>/.
EXTENSION = "parquet.duckdb_extension.wasm"
EXTENSION_VERSION = "v1.1.1"
EXTENSION_SHA256 = {
    "wasm_eh": "e24fb2953c6a80e32d17fa3921f90f1f05ccbfa40f382e77702c1e6af9b79479",
    "wasm_mvp": "e73e280539207f51ca56f3d302ca6051182ef6213999fae9f809bfe2113b9311"}
LICENCES = Path(__file__).resolve().parent / "vendor" / "LICENCES.txt"
VENDOR_CACHE = DATA_DIR / "cache" / "vendor"


def current_doi() -> str:
    """The version DOI CITATION.cff names (kept current at every Zenodo release)."""
    cff = Path(__file__).resolve().parents[2] / "CITATION.cff"
    m = re.search(r"^doi:\s*(\S+)", cff.read_text(), re.M)
    if not m:
        raise ExplorerBuildError(f"no doi in {cff}")
    return m.group(1)

MAX_BYTES = 50 * 1024 * 1024  # GitHub Pages / git friendliness: each file < 50 MB

# The only files ever shipped (basename, without extension). Anything else,
# votes and director_decisions above all, must never be copied.
ALLOWED_TABLES = (
    "proposal_decisions",
    "pay_decisions",
    "policy_versions",
    "institutions",
    "voting_advisers",
    "commitments",
    "voting_scope_notes",
)
PUBLISHED = Path(__file__).resolve().parents[2] / "config" / "published_releases.yaml"
# What a web host or git keeps in the output folder; anything else unknown stops the build.
HOST_FILES = {".git", ".nojekyll", "CNAME"}


def published_manifests() -> dict[str, str]:
    """{version: sha256 of its MANIFEST.sha256} of every release that is public."""
    data = yaml.safe_load(PUBLISHED.read_text()) if PUBLISHED.is_file() else {}
    return {str(k): str(v) for k, v in (data or {}).items()}


class ExplorerBuildError(RuntimeError):
    pass


def _published_hashes(release: Path) -> dict[str, str]:
    """{file: sha256} from the release's own MANIFEST.sha256."""
    manifest = release / "MANIFEST.sha256"
    if not manifest.is_file():
        raise ExplorerBuildError(f"missing {manifest}")
    pairs = (ln.split(maxsplit=1) for ln in manifest.read_text().splitlines() if ln.strip())
    return {name.strip().lstrip("*"): digest for digest, name in pairs}


def build(release: Path, out: Path, draft: bool = False) -> list[Path]:
    """Copy the allowed parquet files and write index.html. Returns the paths
    written. Raises ExplorerBuildError if a file is missing or over the cap."""
    release, out = Path(release), Path(out)
    if not draft:
        # The page prints the DOI CITATION.cff names, so the files must be the ones behind it.
        cited = str(_citation()["version"])
        if release.resolve().name != f"v{cited}":
            raise ExplorerBuildError(
                f"release {release.resolve().name} is not the version CITATION.cff names ({cited}); "
                "publish it on Zenodo and update CITATION.cff first, or build with --draft")
        manifest = release / "MANIFEST.sha256"
        if manifest.is_file() and hashlib.sha256(manifest.read_bytes()).hexdigest() != \
                published_manifests().get(cited):
            raise ExplorerBuildError(f"this folder is not the published {cited}: its MANIFEST.sha256 is not "
                                     f"the one in {PUBLISHED.name}. Build with --draft to look at it")
    foreign = sorted(str(p.relative_to(out)) for p in out.rglob("*") if p.is_file()
                     and p.relative_to(out).parts[0] not in {*HOST_FILES, "vendor", "index.html",
                                                            "LICENCES.txt"}
                     and p.name not in {f"{t}.parquet" for t in ALLOWED_TABLES})
    if foreign:
        raise ExplorerBuildError(f"{out} holds files this program did not write and that would go public "
                                 f"with the page: {', '.join(foreign[:5])}. Use an empty folder")
    facts = release / "facts"
    sources, published = {}, _published_hashes(release)
    for name in ALLOWED_TABLES:
        src = facts / f"{name}.parquet"
        if not src.is_file():
            raise ExplorerBuildError(f"missing {src}")
        if src.stat().st_size >= MAX_BYTES:
            raise ExplorerBuildError(
                f"{src.name} is {src.stat().st_size} bytes, over the {MAX_BYTES} cap")
        with src.open("rb") as fh:
            if hashlib.file_digest(fh, "sha256").hexdigest() != published.get(f"facts/{src.name}"):
                raise ExplorerBuildError(f"{src.name} is not the file the release published "
                                         "(see its MANIFEST.sha256)")
        sources[name] = src
    _check_directions(sources["proposal_decisions"])
    # Built beside the old page and moved in at the end, the page itself last: a build that breaks
    # off never leaves this release's data under another one's DOI.
    new = out.with_name(out.name + ".building")
    shutil.rmtree(new, ignore_errors=True)
    new.mkdir(parents=True)
    for name, src in sources.items():
        shutil.copyfile(src, new / f"{name}.parquet")
    _write_vendor(new / "vendor")
    shutil.copyfile(LICENCES, new / "LICENCES.txt")
    hashes = {name: published[f"facts/{name}.parquet"] for name in sources}
    (new / "index.html").write_text(render_index(release.resolve().name, draft, hashes), encoding="utf-8")
    out.mkdir(parents=True, exist_ok=True)
    (out / "index.html").unlink(missing_ok=True)
    shutil.rmtree(out / "vendor", ignore_errors=True)
    names = sorted((p.name for p in new.iterdir()), key=lambda n: n == "index.html")
    for name in names:
        (new / name).replace(out / name)
    new.rmdir()
    return [p for name in names for p in (sorted((out / name).rglob("*")) if name == "vendor" else [out / name])
            if p.is_file()]


def _check_directions(proposals: Path) -> None:
    """Refuse a release whose own marking misses proposals that today's rule recognises as
    asking to undo their theme: a vote against them would read as opposition to the theme."""
    import pyarrow.parquet as pq

    from .engine import ballot_to_judge, is_rollback, unclear_directions
    cols = ("proposal_id", "institution_id", "adviser_key", "position", "themes", "description", "cusip",
            "issuer_name", "meeting_date", "ballot_key", "oppositional")
    if not set(cols) <= set(pq.read_schema(proposals).names):
        raise ExplorerBuildError(f"{proposals.name} does not say what each proposal asks for")
    table = pq.read_table(proposals, columns=list(cols)).to_pydict()
    rows = [r for r in zip(*(table[c] for c in cols), strict=True) if (r[4] or "").strip(",")]
    wrong = [r[5] for r in rows if r[10] != 1 and is_rollback(r[5])]
    unclear = unclear_directions([ballot_to_judge(r[0], (r[1], r[2]), *r[3:10]) for r in rows])
    if unmarked := [r[5] for r in rows if r[0] in unclear and r[10] != 1]:
        raise ExplorerBuildError(
            f"{len(unmarked)} rows count a proposal as asking for its theme although almost none of the "
            f"theme's usual supporters backed it, e.g. {unmarked[0]!r}. Build a new release first")
    if wrong:
        raise ExplorerBuildError(
            f"{len(wrong)} rows count a proposal as asking for its theme although it asks to undo "
            f"it, e.g. {wrong[0]!r}. Build a new release first")


def _fetch_tarball(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "glasshouse-explorer-build"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return r.read()


def _sri(data: bytes) -> str:
    return "sha512-" + base64.b64encode(hashlib.sha512(data).digest()).decode()


def _duckdb_tarball() -> bytes:
    """The DuckDB-WASM npm tarball, verified against the pinned sha512. Cached
    only after it verifies; a cached copy is re-verified on every use."""
    cached = VENDOR_CACHE / f"duckdb-wasm-{DUCKDB_WASM_VERSION}.tgz"
    if cached.is_file() and _sri(cached.read_bytes()) == DUCKDB_WASM_SHA512:
        return cached.read_bytes()
    data = _fetch_tarball(DUCKDB_WASM_TARBALL)
    if _sri(data) != DUCKDB_WASM_SHA512:
        raise ExplorerBuildError(
            f"DuckDB-WASM tarball sha512 mismatch (got {_sri(data)[:24]}…): refusing to ship it")
    VENDOR_CACHE.mkdir(parents=True, exist_ok=True)
    cached.write_bytes(data)
    return data


def _extension(platform: str) -> bytes:
    """DuckDB's parquet reader for the browser, verified like the tarball."""
    cached = VENDOR_CACHE / EXTENSION_VERSION / platform / EXTENSION
    if cached.is_file() and hashlib.sha256(cached.read_bytes()).hexdigest() == EXTENSION_SHA256[platform]:
        return cached.read_bytes()
    data = _fetch_tarball(f"https://extensions.duckdb.org/{EXTENSION_VERSION}/{platform}/{EXTENSION}")
    if hashlib.sha256(data).hexdigest() != EXTENSION_SHA256[platform]:
        raise ExplorerBuildError(f"{platform}/{EXTENSION} does not match its pinned sha256")
    write_whole(cached, data)
    return data


def _write_vendor(dest: Path) -> list[Path]:
    """Self-host DuckDB-WASM: the committed bundle plus worker/.wasm files
    extracted from the verified tarball. Verification happens before anything
    is written, so a bad tarball ships nothing."""
    bundle = VENDORED_BUNDLE.read_bytes()
    if hashlib.sha256(bundle).hexdigest() != VENDORED_BUNDLE_SHA256:
        raise ExplorerBuildError(f"{VENDORED_BUNDLE.name} does not match its pinned sha256")
    files = {f"{EXTENSION_VERSION}/{p}/{EXTENSION}": _extension(p) for p in EXTENSION_SHA256}
    with tarfile.open(fileobj=io.BytesIO(_duckdb_tarball()), mode="r:gz") as tf:
        for name in VENDOR_FILES:
            member = tf.extractfile(f"package/dist/{name}")
            if member is None:
                raise ExplorerBuildError(f"{name} missing from the DuckDB-WASM tarball")
            files[name] = member.read()
            if len(files[name]) >= MAX_BYTES:
                raise ExplorerBuildError(f"{name} is over the {MAX_BYTES} cap")
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    written = []
    for name, data in {**files, "duckdb-browser.mjs": bundle}.items():
        write_whole(dest / name, data)
        written.append(dest / name)
    return written


def _csp(html: str) -> str:
    """Only this page's own inline module (by hash) and same-origin files may
    run; WASM compilation is allowed, nothing else from anywhere."""
    import re
    inline = re.search(r'<script type="module">(.*?)</script>', html, re.S).group(1)
    digest = base64.b64encode(hashlib.sha256(inline.encode()).digest()).decode()
    return "; ".join((
        "default-src 'self'",
        f"script-src 'self' 'sha256-{digest}' 'wasm-unsafe-eval'",
        "worker-src blob:",
        "connect-src 'self'",
        "style-src 'self' 'unsafe-inline'",
        "img-src 'self' data:",
        "object-src 'none'",
        "base-uri 'none'",
        "form-action 'none'",
    ))


def _catch_all() -> set[str]:
    """Adviser keys that are catch-all buckets, never a policy-bearing manager:
    the engine's own list (datasheet: never comparable)."""
    from . import engine
    return set(engine.CATCH_ALL)


SITE_URL = "https://glasshouse-records.github.io/promises-kept-or-not/"


def _citation() -> dict:
    import yaml
    cff = Path(__file__).resolve().parents[2] / "CITATION.cff"
    return yaml.safe_load(cff.read_text())


def _dataset_jsonld() -> tuple[str, str]:
    """schema.org/Dataset markup (what Google Dataset Search indexes) built
    from CITATION.cff, plus a plain meta description. Returns (json, text)."""
    import html as _h
    cff = _citation()
    doi = str(cff["doi"])
    concept = next((str(i["value"]) for i in cff.get("identifiers", [])
                    if "concept" in str(i.get("description", "")).lower()), doi)
    description = " ".join(str(cff["abstract"]).split())
    ld = {
        "@context": "https://schema.org/",
        "@type": "Dataset",
        "name": cff["title"],
        "description": description,
        "url": SITE_URL,
        "identifier": f"https://doi.org/{doi}",
        "sameAs": [f"https://doi.org/{concept}", cff["repository-code"]],
        "version": str(cff["version"]),
        "datePublished": str(cff["date-released"]),
        "keywords": list(cff["keywords"]),
        "license": "https://creativecommons.org/licenses/by/4.0/",
        "isAccessibleForFree": True,
        "creator": {"@type": "Organization", "name": "Glasshouse"},
        "publisher": {"@type": "Organization", "name": "Glasshouse"},
        "citation": f"https://doi.org/{concept}",
        "distribution": [{
            "@type": "DataDownload",
            "encodingFormat": "application/zip",
            "contentUrl": f"https://zenodo.org/records/{doi.rsplit('.', 1)[-1]}",
        }],
    }
    # No raw "<" inside the element, so the data can never end or open a tag.
    text = (json.dumps(ld, ensure_ascii=False, indent=1)
            .replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026"))
    return text, _h.escape(description, quote=True)


def render_index(release_version: str, draft: bool = False, hashes: dict[str, str] | None = None) -> str:
    ld, meta = _dataset_jsonld()
    html = _HTML.replace("@@JSONLD@@", "{}" if draft else ld).replace("@@META_DESCRIPTION@@", meta)
    if draft:
        release_version = f"DRAFT {html_escape(release_version)}, not published"
        html = html.replace('<meta charset="utf-8">', '<meta charset="utf-8">\n<meta name="robots" content="noindex">')
    for key, val in {
        "@@ISSUED@@": "no DOI" if draft else "DOI @@DOI@@",
        "@@CITE@@": "<b>Do not cite or share this page.</b> It shows an unpublished draft." if draft else
        '<b>Cite it:</b> Glasshouse evidence dataset, release @@RELEASE@@, DOI\n'
        '<a href="https://doi.org/@@DOI@@">@@DOI@@</a>.',
        "@@WASM_VERSION@@": DUCKDB_WASM_VERSION,
        "@@DOI@@": current_doi(),
        "@@REPO@@": html_escape(str(_citation()["repository-code"]).rstrip("/"), quote=True),
        "@@RELEASE@@": release_version,
        "@@SHA256@@": json.dumps(hashes or {}),
        "@@CATCH_ALL@@": json.dumps(sorted(_catch_all())),
    }.items():
        html = html.replace(key, val)
    return html.replace("@@CSP@@", _csp(html))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="glasshouse.explorer", description=__doc__.splitlines()[0])
    ap.add_argument("--draft", action="store_true", help="an unpublished release: marked so, without a DOI")
    ap.add_argument("--release", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    args = ap.parse_args(argv)
    try:
        written = build(args.release, args.out, args.draft)
    except ExplorerBuildError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    for p in written:
        print(f"{p}  {p.stat().st_size:,} bytes")
    return 0


_HTML = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="light dark">
<meta http-equiv="Content-Security-Policy" content="@@CSP@@">
<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'%3E%3Crect width='32' height='32' rx='6' fill='%232547d0'/%3E%3Crect x='8' y='8' width='16' height='16' fill='none' stroke='white' stroke-width='3'/%3E%3C/svg%3E">
<title>Glasshouse explorer</title>
<meta name="description" content="@@META_DESCRIPTION@@">
<script type="application/ld+json">@@JSONLD@@</script>
<style>
:root{
  --bg:#eff3f2; --panel:#fdfefe; --ink:#0d1f26; --muted:#5b6e74;
  --line:#d7e0df; --edge:#c3d2d0; --accent:#2547d0; --accent-soft:#e7ecfb;
  --for:#1e7a5a; --against:#bc3f2e; --abstain:#9a6a00; --other:#8295a0;
  --hold:#9a6a00; --hold-bg:#f6ecd4;
  --shadow:0 1px 0 rgba(13,31,38,.04),0 10px 32px -14px rgba(13,31,38,.22);
  --display:'Avenir Next Condensed','HelveticaNeue-CondensedBold','Arial Narrow',
    Impact,sans-serif;
  --serif:'Iowan Old Style',Palatino,'Palatino Linotype',Georgia,serif;
  --mono:ui-monospace,'SF Mono',Menlo,Consolas,monospace;
  --sans:ui-sans-serif,system-ui,-apple-system,'Segoe UI',Roboto,sans-serif;
}
@media (prefers-color-scheme:dark){:root{
  --bg:#0d181c; --panel:#13242a; --ink:#e6efed; --muted:#92a8ab;
  --line:#23393e; --edge:#2d474d; --accent:#8aa6ff; --accent-soft:#1b2a4d;
  --for:#46ab84; --against:#e06a52; --abstain:#d9b04a;
  --hold:#e3b855; --hold-bg:#33290f;
  --shadow:0 1px 0 rgba(0,0,0,.35),0 12px 34px -14px rgba(0,0,0,.6);
}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.6 var(--serif)}
a{color:var(--accent);text-decoration:none} a:hover{text-decoration:underline}
:focus-visible{outline:2px solid var(--accent);outline-offset:2px;border-radius:2px}
.wrap{max-width:72rem;margin:0 auto;padding:0 1.2rem}
header{border-bottom:1px solid var(--edge);background:var(--bg)}
.wordmark{font:600 1.05rem/1 var(--display);letter-spacing:.34em;text-transform:uppercase;
  padding:.9rem 0;display:block}
.wordmark em{font-style:normal;color:var(--accent);border-left:2px solid var(--accent);
  padding-left:.34em;margin-left:.12em}
h1{font:600 clamp(2rem,6vw,3.4rem)/1 var(--display);text-transform:uppercase;
  letter-spacing:.015em;margin:1.8rem 0 .8rem}
h2{font:600 clamp(1.3rem,3vw,1.7rem)/1.1 var(--display);text-transform:uppercase;
  letter-spacing:.03em;margin:2.4rem 0 .3rem}
.kicker{font:700 .72rem var(--mono);letter-spacing:.22em;color:var(--accent);text-transform:uppercase}
.lede{color:var(--muted);max-width:46rem}
.secnote{color:var(--muted);max-width:46rem;margin:.1rem 0 .9rem;font-size:.95rem}
.card{background:var(--panel);border:1px solid var(--edge);border-radius:10px;
  padding:1.1rem 1.2rem;margin:1rem 0;box-shadow:var(--shadow)}
.caveats{border-left:6px solid var(--hold)}
.caveats ul{margin:.4rem 0;padding-left:1.2rem}
.caveats li{margin:.35rem 0}
.ribbon{display:inline-block;transform:rotate(-3deg);color:var(--hold);
  border:2.5px solid currentColor;border-radius:4px;padding:.18rem .6rem;
  font:700 .72rem var(--mono);letter-spacing:.16em;text-transform:uppercase;
  background:color-mix(in srgb,var(--hold-bg) 55%,transparent)}
.ribbon.ok{color:var(--accent);background:var(--accent-soft)}
.pick{display:grid;grid-template-columns:1fr 1fr;gap:1rem}
@media(max-width:700px){.pick{grid-template-columns:1fr}}
label{display:block;font:700 .7rem var(--mono);letter-spacing:.14em;text-transform:uppercase;
  color:var(--muted);margin-bottom:.25rem}
select{width:100%;font:500 .95rem var(--sans);padding:.55rem .6rem;color:var(--ink);
  background:var(--bg);border:1px solid var(--edge);border-radius:6px}
button{font:600 .85rem var(--sans);padding:.5rem .9rem;color:var(--accent);background:var(--accent-soft);
  border:1px solid var(--edge);border-radius:6px;cursor:pointer}
details{overflow-wrap:anywhere}
.tablewrap{overflow-x:auto;-webkit-overflow-scrolling:touch}
table{border-collapse:collapse;width:100%;font:400 .85rem var(--sans)}
th,td{border-bottom:1px solid var(--line);padding:.4rem .5rem;text-align:left;vertical-align:top}
th{font:700 .66rem var(--mono);letter-spacing:.1em;text-transform:uppercase;color:var(--muted);
  white-space:nowrap}
td.n,th.n{text-align:right;font-family:var(--mono);font-variant-numeric:tabular-nums}
.mono{font-family:var(--mono);font-size:.8rem;word-break:break-all}
.rate{display:flex;align-items:center;gap:.5rem;justify-content:flex-end}
.bar{width:4.5rem;height:.5rem;background:var(--line);border-radius:3px;overflow:hidden}
.bar i{display:block;height:100%;background:var(--for)}
.pos-FOR{color:var(--for);font-weight:700} .pos-AGAINST{color:var(--against);font-weight:700}
.pos-ABSTAIN,.pos-SPLIT{color:var(--abstain);font-weight:700} .pos-NONE{color:var(--other)}
.tl{list-style:none;margin:.5rem 0;padding:0 0 0 1.1rem;border-left:2px solid var(--edge)}
.tl li{position:relative;margin:0 0 .9rem;padding-left:.6rem}
.tl li::before{content:'';position:absolute;left:-1.5rem;top:.5rem;width:.7rem;height:.7rem;
  border-radius:50%;background:var(--accent);border:2px solid var(--bg)}
.tl .d{font:700 .85rem var(--mono)}
.tl .m{color:var(--muted);font:400 .78rem var(--mono)}
#status{font:500 .85rem var(--mono);color:var(--muted);margin:.8rem 0}
#status.err{color:var(--against);font-weight:700}
.stats{display:flex;flex-wrap:wrap;gap:.4rem 1.6rem;margin:.6rem 0 0;font:400 .9rem var(--sans)}
.stats b{font:700 1rem var(--mono)}
footer{margin:3rem 0 2rem;color:var(--muted);font:400 .8rem var(--mono)}
.sub{font:400 .78rem var(--mono);color:var(--muted)}
</style>
</head>
<body>
<header><div class="wrap"><span class="wordmark">Glass<em>house</em> explorer</span></div></header>
<main class="wrap">
<div class="kicker">Release @@RELEASE@@ &middot; @@ISSUED@@</div>
<h1>What they voted, what they said</h1>
<p class="lede">Pick a financial institution and the adviser that votes for its funds. See the
archived voting policies, how its funds voted on shareholder proposals, and each of those votes with a
link to the SEC filing it came from. It runs entirely in your browser on the dataset files shipped with this page.</p>

<section class="card caveats" id="caveats" aria-label="Caveats">
<span class="ribbon">Read first</span>
<ul>
<li><b>It is a lead, not a finding.</b> Theme tags are matched on words and can be wrong. Open the
proposal text and the policy before you write anything.</li>
<li><b>A vote against a proposal is not always a vote against its cause.</b> Some proposals ask a
company to undo or question climate or diversity goals. They are counted on their own rows, marked
&ldquo;asks to undo it, or unclear&rdquo;. That sorting is automatic too.</li>
<li><b>Only the funds on file, not whole firms.</b> Votes are from N-PX filings of the funds we hold.
No row here means no data collected, or a filing that does not say who proposed an item; it never means a
clean record.</li>
<li><b>&ldquo;Shareholder proposal&rdquo; is the filer's own word.</b> Outside the United States most of these are
routine items, such as directors named by a controlling shareholder, and filers mark them differently from
year to year. So no rate is shown over all countries: use one theme, or US companies.</li>
<li><b>2022-23 lines are line-weighted and not comparable.</b> Those filings print no share counts,
so each decision is weighted by how many funds voted, not by shares. Rates are never mixed across
the two bases; they sit on separate rows.</li>
<li><b>Rates use FOR / (FOR + AGAINST)</b> as defined in the dataset's datasheet. SPLIT, NONE and ABSTAIN
items are counted beside the rate, never inside it. The count behind every rate is shown as n.</li>
<li><b><a href="@@REPO@@/blob/main/docs/CORRECTIONS.md">Corrections</a></b> to earlier releases, and
<a href="@@REPO@@/blob/main/docs/KNOWN-GAPS.md">known gaps</a>.</li>
<li>@@CITE@@</li>
</ul>
</section>

<div id="status" role="status">Starting the query engine&hellip; If this line stays for more than a minute,
the page could not load its own program: reload it, or use the <a href="@@REPO@@">dataset files</a>. An old
browser or a script blocker can cause this too.</div>

<section class="card" id="picker" hidden>
<div class="pick">
<div><label for="inst">1. Institution</label><select id="inst"></select></div>
<div><label for="adv">2. Voting adviser</label><select id="adv" disabled></select></div>
</div>
<div class="stats" id="scope"></div>
<div class="secnote" id="notes"></div>
</section>

<div id="results" hidden>
<div id="polsec"><h2>Policy versions</h2>
<p class="secnote">Each archived version of the adviser's voting policy. <b>Authored</b> is the date written
into the document by the manager's own software; <b>captured</b> is when a copy was archived, <b>filed</b>
when the manager handed it to the SEC. Authored is
the stronger evidence of when the policy existed.</p>
<div class="card"><ol class="tl" id="timeline"></ol></div></div>
<p class="card" id="novotes" hidden></p>
<div id="propsec">

<h2>Shareholder proposals by season</h2>
<p class="secnote">Seasons run 1 July to 30 June. &ldquo;Voted for&rdquo; is
FOR / (FOR + AGAINST); n is that denominator. Below 20 votes no rate is shown. &ldquo;US companies&rdquo;
means a US security number (ISIN); most lines of 2022-23 give none and are not in that row.</p>
<div class="pick"><div><label for="theme">Theme filter (applies to this table and the ballots)</label>
<select id="theme"></select></div></div>
<div class="card tablewrap" tabindex="0" role="region" aria-label="Shareholder proposals by season"><table id="seasons"></table></div>

<h2>Shareholder proposals by theme</h2>
<p class="secnote">A proposal can carry several theme tags, so rows overlap. Tags are matched on words.
Read &ldquo;The proposal&rdquo; before the rate: voting for a proposal that asks to undo a goal is not
support for that goal.</p>
<div class="card tablewrap" tabindex="0" role="region" aria-label="Shareholder proposals by theme"><table id="themes"></table></div>
</div>

<div id="paysec"><h2>Say-on-pay (management proposals)</h2>
<p class="secnote">Approval items only; frequency votes are excluded. Same rate definition.</p>
<div class="card tablewrap" tabindex="0" role="region" aria-label="Say-on-pay"><table id="pay"></table></div></div>

<div id="ballotsec"><h2>Individual ballots</h2>
<p class="secnote">One row per decision on a shareholder proposal, security and wording: two share classes, or two
filings that word one item differently, give two rows. The filing link goes to the SEC
N-PX filing the vote came from. Newest first, filtered by the theme above.</p>
<div class="card tablewrap" tabindex="0" role="region" aria-label="Individual ballots"><table id="ballots"></table>
<p><button id="more" hidden>Show more</button> <span class="sub" id="ballotcount"></span></p></div></div>
</div>

<section class="card" id="about"><h2>About this page</h2>
<p><b>Something wrong here?</b> <a href="@@REPO@@/issues">Report it in the project's public list</a>.
Errors are corrected in the next release and listed under
<a href="@@REPO@@/blob/main/docs/CORRECTIONS.md">Corrections</a>.</p>
<p><b>Made with AI.</b> AI systems wrote most of the software behind this data. The votes and the policy
files come from the linked sources. Which adviser voted for which funds, and what a proposal is about, was
sorted by rules that AI systems helped to write.</p>
<p><b>Your data.</b> This page sets no cookies, counts no visits and sends your choices nowhere. It is
hosted by GitHub, which <a href="https://docs.github.com/en/site-policy/privacy-policies/github-general-privacy-statement">logs
the address of every visitor</a>. Links lead to the SEC, the managers and the Internet Archive.</p>
<p><b>Licences.</b> Data: <a href="https://creativecommons.org/licenses/by/4.0/">CC BY 4.0</a>. Policy texts
belong to the managers. Software on this page: <a href="LICENCES.txt">licences</a>.</p></section>

<footer>Glasshouse &middot; release @@RELEASE@@ &middot; @@ISSUED@@ &middot; CC-BY-4.0 &middot;
queries run locally with DuckDB-WASM @@WASM_VERSION@@</footer>
</main>

<script type="module">
import * as duckdb from "./vendor/duckdb-browser.mjs";

// The published files this page was made for. Others, from a half upload or an old cache, are refused.
const SHA256 = @@SHA256@@;
// Every parquet file this page queries (all shipped beside index.html).
const FILES = {
  institutions: "institutions.parquet",
  voting_advisers: "voting_advisers.parquet",
  policy_versions: "policy_versions.parquet",
  commitments: "commitments.parquet",
  proposal_decisions: "proposal_decisions.parquet",
  pay_decisions: "pay_decisions.parquet",
  voting_scope_notes: "voting_scope_notes.parquet",
};
const $ = (id) => document.getElementById(id);
const NULLKEY = "__none__";
const CATCH_ALL = @@CATCH_ALL@@;
const CATCH_LABEL = {
  unlabelled: "voter not identified",
  UNRESOLVED: "voter could not be resolved",
  EXTERNAL: "series advised by an outside manager",
  UNDATED: "meeting date unreadable, adviser unknown",
};
let db, conn;

function status(msg, err = false) {
  const s = $("status"); s.textContent = msg; s.className = err ? "err" : ""; s.hidden = !msg;
}
// Every choice gets a number. An answer that arrives after a newer choice is thrown away, or one
// manager's votes would stand under another manager's name.
let turn = 0;
const STALE = new Error("a newer choice was made");
const on = (f) => async () => {
  turn++;
  try { await f(); } catch (e) {
    if (e === STALE) return;
    $("results").hidden = true;
    status("Error: " + e.message, true); console.error(e);
  }
};
const q = (v) => "'" + String(v).replace(/'/g, "''") + "'";
async function rows(sql) {
  const mine = turn;
  const t = await conn.query(sql);
  if (mine !== turn) throw STALE;
  return t.toArray().map((r) => {
    const o = {};
    for (const f of t.schema.fields) {
      let v = r[f.name];
      if (typeof v === "bigint") v = Number(v);
      o[f.name] = v;
    }
    return o;
  });
}
const fmt = (n) => (n == null ? "" : Number(n).toLocaleString("en-US"));
function el(tag, attrs = {}, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") e.className = v; else if (k === "text") e.textContent = v; else e.setAttribute(k, v);
  }
  for (const k of kids) if (k != null) e.append(k);
  return e;
}
function link(url, text) {
  // only ever link http(s): the data is untrusted text
  if (!/^https?:\/\//i.test(url || "")) return el("span", { text: text + " (no link)" });
  return el("a", { href: url, target: "_blank", rel: "noopener noreferrer", text });
}
function fill(table, head, body, numCols = []) {
  table.replaceChildren();
  const tr = el("tr");
  head.forEach((h, i) => tr.append(el("th", { scope: "col", class: numCols.includes(i) ? "n" : "", text: h })));
  table.append(el("thead", {}, tr));
  const tb = el("tbody");
  if (!body.length) tb.append(el("tr", {}, el("td", { colspan: head.length, text: "No rows." })));
  for (const r of body) {
    const row = el("tr");
    r.forEach((c, i) => {
      const td = el("td", { class: numCols.includes(i) ? "n" : "" });
      td.append(c instanceof Node ? c : document.createTextNode(c == null ? "" : String(c)));
      row.append(td);
    });
    tb.append(row);
  }
  table.append(tb);
}
function rateCell(f, a) {
  const n = f + a;
  if (!n) return "no FOR/AGAINST items";
  if (n < MIN_FOR_RATE) return "too few for a rate (n=" + fmt(n) + ")";
  const p = (100 * f) / n;
  const w = el("div", { class: "rate" }, el("span", { text: p.toFixed(1) + "%" }),
    el("span", { class: "bar" }, el("i", { style: "width:" + p.toFixed(1) + "%" })),
    el("span", { class: "sub", text: "n=" + fmt(n) }));
  return w;
}
const MIN_FOR_RATE = 20;
// Whether a FOR vote helps the theme: the release marks proposals that ask to roll it back.
const ASKS = (undo) => (undo ? "asks to undo it, or unclear" : "no sign that it opposes the theme");
const BASIS = {
  shares: "share-weighted",
  lines: "line-weighted (2022-23 legacy, not comparable)",
  "xml-no-shares": "line-weighted (XML filed no shares)",
};

async function fetchFile(name, label) {
  const res = await fetch(FILES[name] + "?v=" + (SHA256[name] || "").slice(0, 12));
  if (!res.ok) throw new Error("could not load " + FILES[name] + " (HTTP " + res.status + ")");
  const total = Number(res.headers.get("content-length") || 0);
  const reader = res.body.getReader(); const chunks = []; let got = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    chunks.push(value); got += value.length;
    status("Loading " + label + " " + (total ? Math.round((100 * got) / total) + "%" : (got / 1048576).toFixed(1) + " MB"));
  }
  const buf = new Uint8Array(got); let o = 0;
  for (const c of chunks) { buf.set(c, o); o += c.length; }
  if (crypto.subtle && SHA256[name]) {
    const sum = [...new Uint8Array(await crypto.subtle.digest("SHA-256", buf))].map((b) => b.toString(16).padStart(2, "0")).join("");
    if (sum !== SHA256[name]) throw new Error(FILES[name] + " is not the file of this release. The page is being updated: please try again in some minutes");
  }
  await db.registerFileBuffer(FILES[name], buf);
  await conn.query("CREATE OR REPLACE VIEW " + name + " AS SELECT * FROM read_parquet(" + q(FILES[name]) + ")");
}

async function init() {
  // Self-hosted, same-origin bundles (no CDN): see scripts/vendor_duckdb.sh.
  const v = new URL("vendor/", location.href).href;
  const bundle = await duckdb.selectBundle({
    mvp: { mainModule: v + "duckdb-mvp.wasm", mainWorker: v + "duckdb-browser-mvp.worker.js" },
    eh: { mainModule: v + "duckdb-eh.wasm", mainWorker: v + "duckdb-browser-eh.worker.js" },
  });
  // Started from a blob, the worker inherits this page's Content-Security-Policy; started from
  // its address it would have none and could load code from anywhere.
  const code = await (await fetch(bundle.mainWorker)).blob();
  const worker = new Worker(URL.createObjectURL(new Blob([code], { type: "text/javascript" })));
  db = new duckdb.AsyncDuckDB(new duckdb.ConsoleLogger(duckdb.LogLevel.WARNING), worker);
  await db.instantiate(bundle.mainModule, bundle.pthreadWorker);
  conn = await db.connect();
  await conn.query("SET custom_extension_repository = " + q(v.replace(/\/$/, "")));
  for (const n of ["institutions", "voting_advisers", "policy_versions", "commitments", "voting_scope_notes"])
    await fetchFile(n, n);
  await loadBig();
  const list = await rows(`SELECT i.id, i.display_name FROM institutions i
    WHERE EXISTS (SELECT 1 FROM policy_versions p WHERE p.institution = i.id)
       OR EXISTS (SELECT 1 FROM voting_advisers v WHERE v.institution = i.id)
       OR EXISTS (SELECT 1 FROM pd WHERE pd.institution_id = i.id)
       OR EXISTS (SELECT 1 FROM pay WHERE pay.institution_id = i.id)
    ORDER BY i.display_name`);
  const sel = $("inst");
  sel.append(el("option", { value: "", text: "Choose an institution (" + list.length + ")" }));
  for (const r of list) sel.append(el("option", { value: r.id, text: r.display_name }));
  $("picker").hidden = false;
  status("");
  sel.addEventListener("change", on(onInstitution));
  $("adv").addEventListener("change", on(onAdviser));
  $("theme").addEventListener("change", on(renderThemedViews));
  $("more").addEventListener("click", on(moreBallots));
}

async function loadBig() {
  await fetchFile("proposal_decisions", "proposal_decisions (32 MB, once)");
  await fetchFile("pay_decisions", "pay_decisions (17 MB, once)");
  await conn.query(`CREATE OR REPLACE VIEW pd AS SELECT *,
    try_cast(meeting_date AS DATE) AS d,
    CASE WHEN try_cast(meeting_date AS DATE) IS NULL THEN 'undated'
      WHEN month(try_cast(meeting_date AS DATE)) >= 7
        THEN year(try_cast(meeting_date AS DATE)) || '-' || lpad(((year(try_cast(meeting_date AS DATE)) + 1) % 100)::VARCHAR, 2, '0')
      ELSE (year(try_cast(meeting_date AS DATE)) - 1) || '-' || lpad((year(try_cast(meeting_date AS DATE)) % 100)::VARCHAR, 2, '0')
    END AS season
    FROM proposal_decisions`);
  await conn.query(`CREATE OR REPLACE VIEW pay AS SELECT *,
    CASE WHEN try_cast(meeting_date AS DATE) IS NULL THEN 'undated'
      WHEN month(try_cast(meeting_date AS DATE)) >= 7
        THEN year(try_cast(meeting_date AS DATE)) || '-' || lpad(((year(try_cast(meeting_date AS DATE)) + 1) % 100)::VARCHAR, 2, '0')
      ELSE (year(try_cast(meeting_date AS DATE)) - 1) || '-' || lpad((year(try_cast(meeting_date AS DATE)) % 100)::VARCHAR, 2, '0')
    END AS season
    FROM pay_decisions`);
}

let inst = "", adv = null, whole = false;      // whole: no vote of the institution names an adviser
async function onInstitution() {
  inst = $("inst").value;
  $("results").hidden = true; $("scope").replaceChildren();
  const a = $("adv"); a.replaceChildren(); a.disabled = true;
  $("notes").replaceChildren();
  status("");
  if (!inst) return;
  const notes = await rows(`SELECT note FROM voting_scope_notes WHERE institution = ${q(inst)}`);
  if (notes.length) $("notes").append(el("details", { open: "" },
    el("summary", { text: "Who votes these funds: " + notes.length + " note(s). Read before comparing" }),
    el("ul", {}, ...notes.map((x) => el("li", { text: x.note })))));
  // Where no vote carries an adviser key, the policies' keys are no separate choice.
  const keys = await rows(`WITH votekeys AS (
      SELECT DISTINCT adviser_key AS k FROM pd WHERE institution_id = ${q(inst)}
      UNION SELECT DISTINCT adviser_key FROM pay WHERE institution_id = ${q(inst)})
    SELECT k, sum(n) AS n FROM (
      SELECT adviser_key AS k, count(*) AS n FROM pd WHERE institution_id = ${q(inst)} GROUP BY 1
      UNION ALL SELECT adviser_key, 0 FROM pay WHERE institution_id = ${q(inst)} GROUP BY 1
      UNION ALL SELECT adviser_key, 0 FROM policy_versions WHERE institution = ${q(inst)}
        AND NOT (SELECT bool_and(k IS NULL) FROM votekeys)
    ) GROUP BY k ORDER BY n DESC, k`);
  const real = [], catchall = [];
  for (const r of keys) (r.k != null && CATCH_ALL.includes(r.k) ? catchall : real).push(r);
  a.append(el("option", { value: "", text: "Choose an adviser key" }));
  for (const r of real) {
    const label = r.k != null ? r.k : keys.length === 1 ? "(votes not split by adviser)" : "(policies that name no adviser)";
    a.append(el("option", { value: r.k == null ? NULLKEY : r.k, text: label + "  -  " + fmt(r.n) + " proposal decisions" }));
  }
  if (catchall.length) {
    a.append(el("option", { value: "", disabled: "", text: "---- catch-all keys (not a manager) ----" }));
    for (const r of catchall)
      a.append(el("option", { value: r.k, text: r.k + ": " + (CATCH_LABEL[r.k] || "catch-all") +
        ", not comparable with any policy  -  " + fmt(r.n) + " proposal decisions" }));
  }
  a.disabled = false;
  whole = keys.length === 1 && keys[0].k == null;
  // The first entry is the prompt, a second one may be the heading of the catch-all keys.
  if (keys.length === 1) { a.value = keys[0].k == null ? NULLKEY : keys[0].k; await onAdviser(); }
}

const advSql = (col) => (adv === null ? `${col} IS NULL` : `${col} = ${q(adv)}`);

async function onAdviser() {
  const v = $("adv").value;
  $("results").hidden = true;
  status("");
  if (!v) return;
  adv = v === NULLKEY ? null : v;
  status("Querying…");
  const [s] = await rows(`SELECT
    (SELECT count(*) FROM pay WHERE ${base()} AND kind = 'approval') AS pay,
    (SELECT count(*) FROM pd WHERE institution_id = ${q(inst)}) AS elsewhere,
    (SELECT count(*) FROM pd WHERE institution_id = ${q(inst)} AND ${advSql("adviser_key")}) AS decisions,
    (SELECT min(meeting_date) FROM (SELECT meeting_date FROM pd WHERE ${base()} UNION ALL
      SELECT meeting_date FROM pay WHERE ${base()}) WHERE try_cast(meeting_date AS DATE) IS NOT NULL) AS first,
    (SELECT max(meeting_date) FROM (SELECT meeting_date FROM pd WHERE ${base()} UNION ALL
      SELECT meeting_date FROM pay WHERE ${base()}) WHERE try_cast(meeting_date AS DATE) IS NOT NULL) AS last`);
  const sc = $("scope"); sc.replaceChildren();
  for (const [k, val] of [["shareholder-proposal decisions", s.decisions], ["say-on-pay votes", s.pay], ["first meeting", s.first || "n/a"], ["last meeting", s.last || "n/a"]])
    sc.append(el("span", {}, el("b", { text: typeof val === "number" ? fmt(val) : val }), " " + k));
  const catchKey = adv !== null && CATCH_ALL.includes(adv);
  $("propsec").hidden = $("ballotsec").hidden = !s.decisions;
  $("paysec").hidden = !s.pay;
  $("novotes").hidden = !!s.decisions;
  $("novotes").textContent = noVotes(s);
  if (catchKey) {
    $("timeline").replaceChildren(el("li", { text: "For this key no policy applies: " + adv + " is a catch-all bucket (" +
      (CATCH_LABEL[adv] || "not a manager") + "), so no archived policy can be compared with these votes." }));
  } else await renderTimeline();
  const th = await rows(`SELECT t AS theme, count(*) AS n FROM (
      SELECT unnest(string_split(trim(themes, ','), ',')) AS t FROM pd
      WHERE institution_id = ${q(inst)} AND ${advSql("adviser_key")} AND themes <> '') GROUP BY 1 HAVING t <> ''
      ORDER BY n DESC`);
  const ts = $("theme"); ts.replaceChildren(el("option", { value: "@us", text: "All subjects, at US companies" }),
    el("option", { value: "", text: "All subjects, all countries (no rate)" }));
  for (const r of th) ts.append(el("option", { value: r.theme, text: r.theme + " (" + fmt(r.n) + ")" }));
  await renderThemedViews();
  await renderThemes();
  await renderPay();
  $("results").hidden = false; status("");
}

// A filing at the SEC never changes; the manager's own page can, so it is no proof of this version.
function policyLinks(x) {
  const url = x.orig || x.source_url;
  if (/^https:\/\/www\.sec\.gov\/Archives\//.test(url)) return [[url, "SEC filing it is printed in"]];
  const now = [url, "the page it came from, as it is today (may differ)"];
  return x.wayback_timestamp ? [["https://web.archive.org/web/" + x.wayback_timestamp + "/" + url,
    "archived copy, " + x.captured], now] : [now];
}

// Says exactly what is missing, and for whom: this key, or the whole institution.
function noVotes(s) {
  if (s.decisions) return "";
  if (s.elsewhere) return "No shareholder-proposal decision is on file under this adviser key" +
    (s.pay ? ", only say-on-pay votes" : "") + ". Other keys of this institution have " + fmt(s.elsewhere) + ".";
  return "No shareholder-proposal decision of this institution is in the release" +
    (s.pay ? ", only say-on-pay votes" : "") + ". That says what we hold, not how it voted.";
}

async function renderTimeline() {
  const r = await rows(`SELECT p.doc_label, p.adviser_key AS k, p.authored, p.captured, p.wayback_timestamp, p.source_url,
      p.readable, c.url AS orig
    FROM policy_versions p LEFT JOIN commitments c ON c.id = p.commitment_id
    WHERE p.institution = ${q(inst)} AND ${whole ? "true" : advSql("p.adviser_key")}
    ORDER BY coalesce(nullif(p.authored, ''), p.captured), p.commitment_id`);
  const ol = $("timeline"); ol.replaceChildren();
  if (!r.length) {
    const o = await rows(`SELECT DISTINCT adviser_key AS k FROM policy_versions WHERE institution = ${q(inst)} ORDER BY 1`);
    ol.append(el("li", { text: o.length ? "No archived policy version under this adviser key. The release has some under: " +
      o.map((x) => x.k == null ? "(no key)" : x.k).join(", ") + "." : "No archived policy version of this institution is in the release." }));
  } else if (whole) ol.append(el("li", { text: "These votes are not split by adviser. Where several advise the " +
    "funds, a policy below need not govern every vote: see the notes above." }));
  for (const x of r) {
    const links = el("div", { class: "m" });
    for (const [url, text] of policyLinks(x)) { if (links.childNodes.length) links.append(" · "); links.append(link(url, text)); }
    ol.append(el("li", {},
      el("div", { class: "d", text: (x.authored ? "authored " + x.authored : "authored: not in file") +
        "  |  " + (/^https:\/\/www\.sec\.gov\/Archives\//.test(x.orig || x.source_url) ? "filed with the SEC " : "captured ") + (x.captured || "unknown") }),
      el("div", { text: x.doc_label + (whole && x.k ? "  (policy of " + x.k + ")" : "") }), links,
      x.readable ? null : el("div", { class: "m", text: "text could not be read from this file" })));
  }
  ol.prepend(el("li", {}, el("div", { class: "m", text: fmt(r.length) + " version(s)" })));
}

function themeSql() {
  const t = $("theme").value;
  if (t === "@us") return " AND isin_country = 'US'";
  return t ? ` AND themes LIKE ${q("%," + t + ",%")}` : "";
}
const base = () => `institution_id = ${q(inst)} AND ${advSql("adviser_key")}`;

async function renderThemedViews() {
  $("more").hidden = true;
  const pick = $("theme").value, themed = pick !== "" && pick !== "@us";   // without a theme: no direction
  const r = await rows(`SELECT season, weight_basis AS wb,
      ${themed ? "coalesce(oppositional, 1)" : "0"} AS undo, count(*) AS items,
      count(*) FILTER (position='FOR') AS f, count(*) FILTER (position='AGAINST') AS a,
      count(*) FILTER (position='ABSTAIN') AS ab, count(*) FILTER (position='SPLIT') AS sp,
      count(*) FILTER (position='NONE') AS no
    FROM pd WHERE ${base()}${themeSql()} GROUP BY 1,2,3 ORDER BY 1 DESC, 2, 3`);
  fill($("seasons"), ["Season", "Weighting", "The proposal", "Items", "FOR", "AGAINST", "ABSTAIN", "SPLIT", "NONE", "Voted for (n)"],
    r.map((x) => [x.season, BASIS[x.wb] || x.wb, themed ? ASKS(x.undo) : "any", fmt(x.items), fmt(x.f), fmt(x.a), fmt(x.ab), fmt(x.sp), fmt(x.no),
      pick ? rateCell(x.f, x.a) : "not comparable: pick a theme or US companies"]),
    [3, 4, 5, 6, 7, 8, 9]);
  await moreBallots(true);
}

async function renderThemes() {
  const r = await rows(`SELECT t AS theme, undo, wb, count(*) AS items, count(*) FILTER (p='FOR') AS f,
      count(*) FILTER (p='AGAINST') AS a, count(*) FILTER (p NOT IN ('FOR', 'AGAINST')) AS other FROM (
      SELECT unnest(string_split(trim(themes, ','), ',')) AS t, coalesce(oppositional, 1) AS undo,
      weight_basis AS wb, position AS p
      FROM pd WHERE ${base()} AND themes <> '') WHERE t <> '' GROUP BY 1,2,3 ORDER BY 1,2,3`);
  fill($("themes"), ["Theme", "The proposal", "Weighting", "Items", "FOR", "AGAINST", "Other", "Voted for (n)"],
    r.map((x) => [x.theme, ASKS(x.undo), BASIS[x.wb] || x.wb, fmt(x.items), fmt(x.f), fmt(x.a), fmt(x.other), rateCell(x.f, x.a)]), [3, 4, 5, 6]);
}

async function renderPay() {
  const r = await rows(`SELECT season, weight_basis AS wb, count(*) AS items,
      count(*) FILTER (position='FOR') AS f, count(*) FILTER (position='AGAINST') AS a,
      count(*) FILTER (position NOT IN ('FOR', 'AGAINST')) AS other
    FROM pay WHERE institution_id = ${q(inst)} AND ${advSql("adviser_key")} AND kind = 'approval'
    GROUP BY 1,2 ORDER BY 1 DESC, 2`);
  fill($("pay"), ["Season", "Weighting", "Items", "FOR", "AGAINST", "Other", "Voted for (n)"],
    r.map((x) => [x.season, BASIS[x.wb] || x.wb, fmt(x.items), fmt(x.f), fmt(x.a), fmt(x.other), rateCell(x.f, x.a)]), [2, 3, 4, 5]);
}

const PAGE = 100; let shown = 0, totalBallots = 0;
async function moreBallots(reset) {
  const t = $("ballots");
  if (reset === true) {
    const [c] = await rows(`SELECT count(*) AS n FROM pd WHERE ${base()}${themeSql()}`);
    totalBallots = c.n; shown = 0;
    t.replaceChildren();
    const tr = el("tr");
    ["Meeting", "Company", "Proposal", "Vote", "Lines", "Weighting", "Themes", "The proposal", "SEC filing"]
      .forEach((h, i) => tr.append(el("th", { scope: "col", class: i === 4 ? "n" : "", text: h })));
    t.append(el("thead", {}, tr), el("tbody"));
  }
  const r = await rows(`SELECT meeting_date, issuer_name, description, position, n_lines, weight_basis,
      themes, coalesce(oppositional, 1) AS undo, source_url, accession FROM pd WHERE ${base()}${themeSql()}
    ORDER BY d DESC NULLS LAST, issuer_name, proposal_id LIMIT ${PAGE} OFFSET ${shown}`);
  const tb = t.querySelector("tbody");
  for (const x of r) {
    const d = (x.description || "");
    tb.append(el("tr", {},
      el("td", { class: "mono", text: x.meeting_date }), el("td", { text: x.issuer_name }),
      d.length > 160 ? el("td", {}, el("details", {}, el("summary", { text: d.slice(0, 157) + "..." }), d)) : el("td", { text: d }),
      el("td", { class: "pos-" + x.position, text: x.position }),
      el("td", { class: "n", text: fmt(x.n_lines) }),
      el("td", { text: x.weight_basis === "shares" ? "shares" : "lines" }),
      el("td", { text: (x.themes || "").replace(/^,|,$/g, "").replace(/,/g, ", ") }),
      el("td", { text: (x.themes || "").replace(/,/g, "") ? ASKS(x.undo) : "" }),
      el("td", { class: "mono" }, link(x.source_url, x.accession))));
  }
  shown += r.length;
  $("ballotcount").textContent = "Showing " + fmt(shown) + " of " + fmt(totalBallots) + " decisions";
  $("more").hidden = shown >= totalBallots;
}

init().catch((e) => { status("Could not start: " + e.message, true); console.error(e); });
</script>
</body>
</html>
"""

if __name__ == "__main__":
    raise SystemExit(main())
