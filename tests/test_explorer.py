"""The static explorer ships only the allowed small parquet files and runs only
its own, pinned code: DuckDB-WASM is self-hosted from a hash-verified npm
tarball, never loaded from a CDN, and a Content-Security-Policy enforces it."""
import base64
import hashlib
import io
import json
import re
import shutil
import subprocess
import tarfile
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from glasshouse import explorer


def _fake_tarball() -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for name in explorer.VENDOR_FILES:
            data = f"// fake {name}".encode()
            info = tarfile.TarInfo(f"package/dist/{name}")
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def _sri(data: bytes) -> str:
    return "sha512-" + base64.b64encode(hashlib.sha512(data).digest()).decode()


@pytest.fixture(autouse=True)
def offline_vendor(monkeypatch, tmp_path):
    """Tests never touch the network or the real cache: serve a fake tarball
    pinned to its own hash."""
    tgz = _fake_tarball()
    monkeypatch.setattr(explorer, "VENDOR_CACHE", tmp_path / "vendor-cache")
    monkeypatch.setattr(explorer, "_fetch_tarball",
                        lambda url: b"parquet reader" if url.endswith(explorer.EXTENSION) else tgz)
    monkeypatch.setattr(explorer, "EXTENSION_SHA256", dict.fromkeys(
        explorer.EXTENSION_SHA256, hashlib.sha256(b"parquet reader").hexdigest()))
    monkeypatch.setattr(explorer, "DUCKDB_WASM_SHA512", _sri(tgz))
    monkeypatch.setattr(explorer, "PUBLISHED", tmp_path / "published.yaml")
    return tgz


NAME = f"v{explorer._citation()['version']}"


def _release(tmp_path, extra=("votes", "director_decisions", "holdings")):
    facts = tmp_path / NAME / "facts"
    facts.mkdir(parents=True)
    for name in (*explorer.ALLOWED_TABLES, *extra):
        pq.write_table(pa.table({"x": [1, 2, 3]}), facts / f"{name}.parquet")
    _proposals(tmp_path / NAME, [("Report on climate risk", ",climate,", 0)])
    _manifest(tmp_path / NAME)
    return tmp_path / NAME


def _proposals(release, rows, voters=("a",), positions=("AGAINST",)):
    """rows: (title, themes, marked as asking to undo); every voter votes on every one."""
    out = [{"proposal_id": f"{v}{n}", "institution_id": v, "adviser_key": "", "position": p, "themes": themes,
            "description": title, "cusip": f"{n:06d}AA1", "issuer_name": f"C{n}", "meeting_date": "2026-05-27",
            "ballot_key": title.lower(), "oppositional": undo}
           for n, (title, themes, undo) in enumerate(rows)
           for v, p in zip(voters, positions if len(rows) == 1 else [positions[n % len(positions)]] * len(voters),
                           strict=True)]
    pq.write_table(pa.Table.from_pylist(out), release / "facts" / "proposal_decisions.parquet")


def _manifest(release, publish=True):
    m = release / "MANIFEST.sha256"
    m.write_text("".join(f"{hashlib.sha256(f.read_bytes()).hexdigest()}  facts/{f.name}\n"
                         for f in sorted((release / "facts").iterdir())))
    if publish:
        explorer.PUBLISHED.write_text(f'"{NAME[1:]}": {hashlib.sha256(m.read_bytes()).hexdigest()}\n')


def test_copies_only_allowed_files(tmp_path):
    out = tmp_path / "out"
    explorer.build(_release(tmp_path), out)
    names = {p.name for p in out.iterdir()}
    assert names == {f"{t}.parquet" for t in explorer.ALLOWED_TABLES} | {"index.html", "vendor", "LICENCES.txt"}
    for banned in ("votes", "director_decisions"):
        assert not (out / f"{banned}.parquet").exists()


@pytest.mark.parametrize("name", ["votes.parquet", "votes.csv", "facts/votes.parquet", "notes-private.txt"])
def test_files_from_elsewhere_in_the_output_folder_stop_the_build(tmp_path, name):
    out = tmp_path / "out"
    explorer.build(_release(tmp_path), out)
    (out / ".nojekyll").touch()
    explorer.build(tmp_path / NAME, out)                    # its own files and the host's: fine
    (out / name).parent.mkdir(exist_ok=True)
    (out / name).write_text("private")
    with pytest.raises(explorer.ExplorerBuildError, match="would go public"):
        explorer.build(tmp_path / NAME, out)
    assert (out / name).read_text() == "private"            # and nothing is deleted


def test_every_shipped_file_under_cap(tmp_path, monkeypatch):
    out = tmp_path / "out"
    explorer.build(_release(tmp_path), out)
    assert all(p.stat().st_size < explorer.MAX_BYTES for p in out.rglob("*") if p.is_file())
    monkeypatch.setattr(explorer, "MAX_BYTES", 10)
    with pytest.raises(explorer.ExplorerBuildError, match="cap"):
        explorer.build(_release(tmp_path / "b"), tmp_path / "out2")


def test_missing_table_fails(tmp_path):
    rel = _release(tmp_path)
    (rel / "facts" / "commitments.parquet").unlink()
    with pytest.raises(explorer.ExplorerBuildError, match="missing"):
        explorer.build(rel, tmp_path / "out")


def test_pins_exact_duckdb_wasm_version(tmp_path):
    explorer.build(_release(tmp_path), tmp_path / "out")
    html = (tmp_path / "out" / "index.html").read_text()
    assert f"DuckDB-WASM {explorer.DUCKDB_WASM_VERSION}" in html
    assert "@latest" not in html and "@@" not in html


def test_no_code_is_loaded_from_another_origin(tmp_path):
    """A compromised CDN must not be able to change what visitors see."""
    explorer.build(_release(tmp_path), tmp_path / "out")
    html = (tmp_path / "out" / "index.html").read_text()
    assert "cdn.jsdelivr" not in html and "getJsDelivrBundles" not in html
    assert 'from "./vendor/duckdb-browser.mjs"' in html
    assert not re.search(r"<script[^>]+src=", html)
    assert "importScripts" not in html


def test_csp_allows_only_the_pages_own_code(tmp_path):
    explorer.build(_release(tmp_path), tmp_path / "out")
    html = (tmp_path / "out" / "index.html").read_text()
    m = re.search(r'<meta http-equiv="Content-Security-Policy" content="([^"]+)">', html)
    assert m, "no CSP"
    csp = dict(d.strip().split(" ", 1) for d in m.group(1).split(";") if d.strip())
    inline = re.search(r'<script type="module">(.*?)</script>', html, re.S).group(1)
    digest = base64.b64encode(hashlib.sha256(inline.encode()).digest()).decode()
    assert f"'sha256-{digest}'" in csp["script-src"]
    assert "'unsafe-inline'" not in csp["script-src"] and "http" not in csp["script-src"]
    for d in ("default-src", "connect-src"):
        assert csp[d] == "'self'", d
    # Only from a blob does the worker inherit this policy; from its address it has none.
    assert csp["worker-src"] == "blob:"
    assert csp["object-src"] == "'none'" and csp["base-uri"] == "'none'"
    assert "new Worker(URL.createObjectURL(" in html and "new Worker(bundle" not in html


def test_the_parquet_reader_is_served_beside_the_page(tmp_path, monkeypatch):
    out = tmp_path / "out"
    explorer.build(_release(tmp_path), out)
    for platform in ("wasm_eh", "wasm_mvp"):
        assert (out / "vendor" / explorer.EXTENSION_VERSION / platform / explorer.EXTENSION).is_file()
    assert "SET custom_extension_repository" in (out / "index.html").read_text()
    monkeypatch.setattr(explorer, "VENDOR_CACHE", tmp_path / "empty")
    monkeypatch.setitem(explorer.EXTENSION_SHA256, "wasm_eh", "0" * 64)
    with pytest.raises(explorer.ExplorerBuildError, match="pinned"):
        explorer.build(tmp_path / NAME, tmp_path / "out2")


def test_a_release_that_counts_roll_backs_as_support_is_refused(tmp_path):
    rel = _release(tmp_path)
    undo = "Report on Risks of Climate Commitments: rescind the climate goals"
    from glasshouse.engine import is_rollback
    undo = next(t for t in (undo, "Request to cease DEI efforts", "Consider ending DEI goals in executive pay",
                            "Rescind the racial equity audit") if is_rollback(t))
    _proposals(rel, [(undo, ",x,", 0)])
    _manifest(rel)
    with pytest.raises(explorer.ExplorerBuildError, match="asks to undo"):
        explorer.build(rel, tmp_path / "out")
    _proposals(rel, [(undo, ",x,", 1)])
    _manifest(rel)
    explorer.build(rel, tmp_path / "out")


def test_a_release_with_unmarked_doubtful_directions_is_refused(tmp_path):
    """2,731 decisions stood on the page as "no sign that it opposes the theme" although the usual supporters of
    climate proposals had turned them down: opponents had filed them."""
    rel, voters = _release(tmp_path), ("a", "b", "c", "d", "e")
    real = [(f"Report on climate risk number {n}", ",climate,", 0) for n in range(30)]
    _proposals(rel, [*real, ("Audit of climate transition policies", ",climate,", 0)], voters, ("FOR",) * 30 + ("AGAINST",))
    _manifest(rel)
    with pytest.raises(explorer.ExplorerBuildError, match="usual supporters"):
        explorer.build(rel, tmp_path / "out")
    _proposals(rel, [*real, ("Audit of climate transition policies", ",climate,", 1)], voters, ("FOR",) * 30 + ("AGAINST",))
    _manifest(rel)
    explorer.build(rel, tmp_path / "out")


@pytest.mark.parametrize("name", [f"{NAME}.2", NAME[1:], "v2099-12-06", "latest", "draft-2027-01-01", "V2099-01-01"])
def test_a_release_cannot_borrow_another_releases_doi(tmp_path, name):
    rel = _release(tmp_path).rename(tmp_path / name)
    with pytest.raises(explorer.ExplorerBuildError, match="CITATION.cff"):
        explorer.build(rel, tmp_path / "out")


def test_changed_data_under_a_published_name_gets_no_doi(tmp_path):
    rel = _release(tmp_path)
    explorer.build(rel, tmp_path / "out")
    _proposals(rel, [("Report on climate risk", ",climate,", 0)], ("invented",))
    _manifest(rel, publish=False)                           # complete and consistent, but another release
    with pytest.raises(explorer.ExplorerBuildError, match="not the published"):
        explorer.build(rel, tmp_path / "out")
    explorer.build(rel, tmp_path / "draft", draft=True)
    page = (tmp_path / "draft" / "index.html").read_text()
    assert explorer.current_doi() not in page and page.count("not published") >= 2 and "noindex" in page


def test_vendor_files_come_from_the_verified_tarball(tmp_path):
    out = tmp_path / "out"
    explorer.build(_release(tmp_path), out)
    vend = {p.name for p in (out / "vendor").iterdir()}
    assert vend == {*explorer.VENDOR_FILES, "duckdb-browser.mjs", explorer.EXTENSION_VERSION}
    assert (out / "vendor" / "duckdb-eh.wasm").read_text() == "// fake duckdb-eh.wasm"


def test_a_tampered_tarball_is_rejected_and_nothing_ships(tmp_path, monkeypatch):
    monkeypatch.setattr(explorer, "DUCKDB_WASM_SHA512", _sri(b"the real one"))
    monkeypatch.setattr(explorer, "VENDOR_CACHE", tmp_path / "cache")
    with pytest.raises(explorer.ExplorerBuildError, match="sha512"):
        explorer.build(_release(tmp_path), tmp_path / "out")
    assert not (tmp_path / "out" / "vendor").exists()
    assert not list((tmp_path / "cache").glob("*.tgz"))      # a bad download is not cached


def test_committed_bundle_matches_its_pin():
    data = explorer.VENDORED_BUNDLE.read_bytes()
    assert hashlib.sha256(data).hexdigest() == explorer.VENDORED_BUNDLE_SHA256


def test_page_references_every_shipped_parquet_and_no_other(tmp_path):
    explorer.build(_release(tmp_path), tmp_path / "out")
    html = (tmp_path / "out" / "index.html").read_text()
    referenced = set(re.findall(r'"([a-z_]+\.parquet)"', html))
    assert referenced == {f"{t}.parquet" for t in explorer.ALLOWED_TABLES}
    assert "votes.parquet" not in html and "director_decisions" not in html


def test_page_carries_caveats_and_doi(tmp_path):
    explorer.build(_release(tmp_path), tmp_path / "out")
    html = (tmp_path / "out" / "index.html").read_text()
    assert explorer.current_doi() in html
    assert "KNOWN-GAPS.md" in html and "not a finding" in html and "line-weighted" in html


def _html(tmp_path):
    explorer.build(_release(tmp_path), tmp_path / "out")
    return (tmp_path / "out" / "index.html").read_text()


def test_catch_all_keys_come_from_engine_and_are_labelled(tmp_path):
    from glasshouse import engine
    html = _html(tmp_path)
    m = re.search(r"const CATCH_ALL = (\[.*?\]);", html)
    assert m, "page must embed the catch-all list"
    keys = set(json.loads(m.group(1)))
    assert keys >= set(engine.CATCH_ALL) | {engine.UNDATED}
    assert "not comparable with any policy" in html
    assert "no policy applies" in html


def test_institution_list_covers_pay_only_institutions(tmp_path):
    html = _html(tmp_path)
    assert "FROM pay_decisions" in html or "FROM pay " in html
    assert "only say-on-pay votes" in html


def test_inline_favicon(tmp_path):
    html = _html(tmp_path)
    assert re.search(r'<link rel="icon" href="data:image/svg\+xml', html)


def test_explorer_cites_the_doi_in_citation_cff():
    """The explorer must cite the release CITATION.cff names, not a stale constant."""
    import re
    from pathlib import Path

    from glasshouse import explorer
    cff = (Path(__file__).resolve().parents[1] / "CITATION.cff").read_text()
    doi = re.search(r"^doi:\s*(\S+)", cff, re.M).group(1)
    assert explorer.current_doi() == doi


def _jsonld(html):
    import json
    blocks = re.findall(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)
    assert len(blocks) == 1
    return json.loads(blocks[0])


def test_page_describes_the_dataset_for_dataset_search(tmp_path):
    """Google Dataset Search indexes schema.org/Dataset markup: the page must
    say what the data is, who publishes it, its licence and where to get it."""
    import yaml
    cff = yaml.safe_load((explorer.Path(explorer.__file__).resolve().parents[2]
                          / "CITATION.cff").read_text())
    html = _html(tmp_path)
    ld = _jsonld(html)
    assert ld["@context"] == "https://schema.org/" and ld["@type"] == "Dataset"
    assert 50 <= len(ld["description"]) <= 5000
    assert ld["license"] == "https://creativecommons.org/licenses/by/4.0/"
    assert ld["creator"] == {"@type": "Organization", "name": "Glasshouse"}
    assert ld["isAccessibleForFree"] is True
    assert ld["version"] == cff["version"]
    assert ld["identifier"] == f"https://doi.org/{cff['doi']}"
    assert set(cff["keywords"]) <= set(ld["keywords"])
    assert ld["distribution"][0]["contentUrl"].startswith("https://zenodo.org/records/")
    meta = re.search(r'<meta name="description" content="([^"]+)">', html)
    assert meta and len(meta.group(1)) > 50


def test_dataset_markup_cannot_close_its_own_script(tmp_path, monkeypatch):
    """CITATION.cff text is embedded in a script element: a '</script>' inside
    it must not end the element early."""
    real = explorer._citation
    monkeypatch.setattr(explorer, "_citation",
                        lambda: {**real(), "abstract": "x" * 60 + "</script><img src=x onerror=alert(1)>"})
    html = _html(tmp_path)
    assert "<img src=x" not in html
    assert _jsonld(html)["description"].endswith("onerror=alert(1)>")



def test_build_refuses_a_release_citation_cff_does_not_name(tmp_path, monkeypatch):
    """Dry run 2026-12-18: building v2026-12-05 before its Zenodo record existed
    produced a page saying 'Release v2026-12-05' that cited the 2026-11-30 DOI.
    A dated release must match CITATION.cff's version, or nothing is built."""
    rel = _release(tmp_path)
    dated = rel.rename(tmp_path / "v2099-01-01")
    out = tmp_path / "site"
    with pytest.raises(explorer.ExplorerBuildError, match="CITATION.cff"):
        explorer.build(dated, out)
    assert not (out / "index.html").exists()


def test_build_accepts_the_release_citation_cff_names(tmp_path, monkeypatch):
    version = str(explorer._citation()["version"])
    dated = _release(tmp_path).rename(tmp_path / f"v{version}")
    explorer.build(dated, tmp_path / "site")
    assert (tmp_path / "site" / "index.html").exists()


# ---------------------------------------------------------------- what the page says

def _run_page_code(tail: str) -> str:
    """Run the page's own functions (all but the start-up call) in Node with a stand-in page."""
    code = re.search(r'<script type="module">(.*?)</script>', explorer.render_index("vX"), re.S)[1]
    code = re.sub(r"^import .*$", "", code, flags=re.M)
    code = code[:code.index("init().catch(")]
    stub = """
const made = {};
class Node { constructor(tag){this.tag=tag;this.kids=[];this.attrs={};this.value="";}
  append(...k){this.kids.push(...k);} replaceChildren(...k){this.kids=k;}
  setAttribute(k,v){this.attrs[k]=v;} set textContent(t){this.kids=[t];}
  querySelector(){return this.kids[1];}
  get text(){return this.kids.map(k=>k instanceof Node?k.text:String(k)).join(" | ");}}
const document = {createElement:(t)=>new Node(t), createTextNode:(t)=>t,
  getElementById:(i)=>made[i]??=new Node(i)};
"""
    return subprocess.run(["node", "--input-type=module", "-e", stub + code + tail], check=True,
                          capture_output=True, text=True).stdout


def test_the_page_links_only_to_web_addresses():
    out = _run_page_code("""
for (const u of ["javascript:alert(1)", " javascript:alert(1)", "data:text/html,x", "", null,
                 "//evil.example", "https://www.sec.gov/x"])
  console.log(link(u, "t").attrs.href ?? "no link");""").splitlines()
    assert out == ["no link"] * 6 + ["https://www.sec.gov/x"]


def test_a_proposal_that_undoes_a_theme_never_counts_as_support_for_it():
    out = _run_page_code("""
let asked = [];
conn = {query: async (sql) => { asked.push(sql); return {schema:{fields:
  ["theme","undo","wb","items","f","a","other"].map((name)=>({name}))}, toArray: () => [
  {theme:"climate",undo:0n,wb:"shares",items:40n,f:4n,a:36n,other:0n},
  {theme:"climate",undo:1n,wb:"shares",items:30n,f:30n,a:0n,other:0n}]}; }};
await renderThemes();
console.log(made.themes.kids[1].kids.map((r) => r.text).join("\\n"));
console.log(asked[0].includes("coalesce(oppositional, 1)") && asked[0].includes("GROUP BY 1,2,3"));""")
    assert "climate | no sign that it opposes the theme | share-weighted | 40 | 4 | 36 | 0 | 10.0%" in out
    assert "climate | asks to undo it, or unclear | share-weighted | 30 | 30 | 0 | 0 | 100.0%" in out
    assert out.strip().endswith("true")


def test_no_rate_is_shown_over_all_countries_and_no_count_of_other_firms_funds():
    """BlackRock "fell" from 56% to 10% in a year: its filings had stopped calling the routine items
    of Chinese companies shareholder proposals. And 67 of the 74 funds shown for GQG were others'."""
    page = explorer._HTML
    assert 'pick ? rateCell(x.f, x.a) : "not comparable' in page
    assert page.index('value: "@us"') < page.index("all countries (no rate)")     # the first is preset
    assert "isin_country = 'US'" in page
    assert "fund series on file" not in page and "SEC filings with these votes" not in page
    assert "the filer's own word" in page


def test_a_handful_of_votes_gets_no_percentage():
    out = _run_page_code('console.log(rateCell(0, 3), rateCell(0, 20).text, rateCell(0, 0));')
    assert "too few for a rate (n=3)" in out and "0.0%" in out and "no FOR/AGAINST" in out


def test_only_the_published_files_are_shipped(tmp_path):
    rel = _release(tmp_path)
    pq.write_table(pa.table({"x": [9]}), rel / "facts" / "pay_decisions.parquet")
    with pytest.raises(explorer.ExplorerBuildError, match="pay_decisions"):
        explorer.build(rel, tmp_path / "out")
    assert not (tmp_path / "out").exists()
    (rel / "MANIFEST.sha256").unlink()
    with pytest.raises(explorer.ExplorerBuildError, match="MANIFEST"):
        explorer.build(rel, tmp_path / "out")


def test_the_page_says_who_made_it_how_to_correct_it_and_what_it_collects(tmp_path):
    explorer.build(_release(tmp_path), tmp_path / "out")
    page = (tmp_path / "out/index.html").read_text()
    for words in ("Made with AI", "Something wrong here?", "CORRECTIONS.md", "sets no cookies",
                  "logs\nthe address of every visitor", "LICENCES.txt"):
        assert words in page, words
    licences = (tmp_path / "out/LICENCES.txt").read_text()
    assert "Stichting DuckDB Foundation" in licences and "END OF TERMS" in licences


def test_what_is_missing_is_said_of_the_key_or_the_institution_whichever_is_true():
    out = _run_page_code("""
for (const s of [{decisions: 5, pay: 1, elsewhere: 5}, {decisions: 0, pay: 3, elsewhere: 1200},
                 {decisions: 0, pay: 0, elsewhere: 7}, {decisions: 0, pay: 9, elsewhere: 0}])
  console.log(noVotes(s) || "-");""").splitlines()
    assert out[0] == "-"
    assert "this adviser key, only say-on-pay votes. Other keys of this institution have 1,200" in out[1]
    assert "say-on-pay" not in out[2] and "Other keys" in out[2]
    assert out[3].startswith("No shareholder-proposal decision of this institution") and "what we hold" in out[3]


def test_only_a_real_archive_is_called_an_archived_copy():
    out = _run_page_code("""
const u = "https://m.example/policy.pdf", sec = "https://www.sec.gov/Archives/edgar/data/1/x.htm";
for (const x of [{orig: u, captured: "2024-01-02", wayback_timestamp: "20240102"}, {orig: u}, {source_url: sec}])
  console.log(JSON.stringify(policyLinks(x)));""").splitlines()
    assert "https://web.archive.org/web/20240102/https://m.example" in out[0] and "archived copy" in out[0]
    assert "archived" not in out[1] and "may differ" in out[1]
    assert "SEC filing" in out[2] and "may differ" not in out[2]


def test_a_late_answer_never_stands_under_another_managers_name(tmp_path):
    """Someone going down the list with the arrow keys saw State Street's votes under BlackRock."""
    node = shutil.which("node")
    if not node:
        pytest.skip("needs node")
    _html(tmp_path)
    done = subprocess.run([node, Path(__file__).with_name("page_in_node.mjs"), tmp_path / "out" / "index.html"],
                          capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    out = json.loads(done.stdout)
    companies = out.pop("companies")
    assert companies == [f"C{n}" for n in range(200)]             # "Show more" clicked twice at once
    outside = out.pop("outside")
    assert outside["chosen"] == "EXTERNAL" and outside["visible"] and "no policy applies" in outside["policies"]
    assert len(out) == 7
    for state in out.values():
        assert state["visible"] and "votes of quick" in state["seasons"] and "slow" not in state["seasons"] + state["notes"]


def test_a_long_address_in_a_note_does_not_widen_the_page_on_a_phone():
    """2026-12-30: the notes on who votes print SEC addresses; at 375 pixels the page was 763 wide."""
    assert "details{overflow-wrap:anywhere}" in Path(explorer.__file__).read_text()
