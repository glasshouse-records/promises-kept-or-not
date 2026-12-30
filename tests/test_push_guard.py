"""The guard that keeps the owner's name out of the public repository."""

from __future__ import annotations

import bz2
import gzip
import importlib.util
import io
import lzma
import os
import subprocess
import sys
import unicodedata
import zipfile
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts/push_guard.py"
spec = importlib.util.spec_from_file_location("push_guard", SCRIPT)
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)

SECRET = "Quillon Zebrafinch"                      # invented
FOREIGN = "Jörg Quarzmann"


@pytest.fixture()
def repo(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env |= {"HOME": str(home), "GIT_CONFIG_NOSYSTEM": "1", "TZ": "UTC", "GIT_AUTHOR_NAME": "Glasshouse",
            "GIT_AUTHOR_EMAIL": "x@example.invalid", "GIT_COMMITTER_NAME": "Glasshouse",
            "GIT_COMMITTER_EMAIL": "x@example.invalid"}
    monkeypatch.setattr(os, "environ", env)
    work, remote = tmp_path / "work", tmp_path / "remote.git"

    def run(*args, **kw):
        return subprocess.run(args, cwd=work, env=kw.pop("env", env), capture_output=True, text=True,
                              **kw)
    work.mkdir()
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True, env=env)
    run("git", "init", "-q", "-b", "main", check=True)
    run("git", "remote", "add", "origin", str(remote), check=True)
    (work / "scripts").mkdir()
    (work / "scripts/push_guard.py").write_text(SCRIPT.read_text())
    run(sys.executable, "scripts/push_guard.py", "install", check=True)
    (work / ".git/private-words").write_text(f"{SECRET}\nzebrafinch-dev\n{FOREIGN}\nLiu\n")
    run("git", "add", ".", check=True)
    run("git", "commit", "-qm", "start", check=True)
    first = run("git", "push", "-q", "origin", "main")
    assert first.returncode == 0, first.stderr                   # an innocent push goes through
    return work, run, env


def _commit(run, message="work", env=None):
    run("git", "add", "-A", check=True)
    run("git", "commit", "-qm", message, check=True, **({"env": env} if env else {}))


@pytest.mark.parametrize("where", ["first line of a long file", "binary", "utf-16", "file name",
                                   "message", "author", "separated", "deleted again", "zone"])
def test_the_name_never_leaves(repo, where):
    work, run, env = repo
    text, message, use = "harmless", "work", None
    data = {"first line of a long file": (SECRET + "\n" + "x\n" * 300_000).encode(),
            "binary": b"\x00\xff" + SECRET.encode() + b"\x00", "utf-16": SECRET.encode("utf-16"),
            "separated": b"/Users/quillon_zebrafinch/x", "deleted again": SECRET.upper().encode()
            }.get(where, text.encode())
    name = "zebrafinch-dev.txt" if where == "file name" else "notes.bin"
    if where == "message":
        message = f"thanks to {SECRET}"
    if where == "author":
        use = env | {"GIT_AUTHOR_NAME": SECRET}
    if where == "zone":
        use = env | {"TZ": "Europe/Zurich"}
    (work / name).write_bytes(data)
    _commit(run, message, use)
    if where == "deleted again":
        (work / name).unlink()
        _commit(run, "tidy")
    r = run("git", "push", "origin", "main")
    assert r.returncode != 0 and "Nothing was sent" in r.stderr
    assert "ebrafinch" not in r.stderr                            # and the refusal does not repeat it


@pytest.mark.parametrize("name", ["zebrafinch-dev.txt", "Quillon/Zebrafinch.txt"])
def test_a_file_name_in_an_earlier_commit_is_seen(repo, name):
    """Renamed before the push: the last commit is clean, the one before is sent all the same."""
    work, run, _ = repo
    (work / name).parent.mkdir(exist_ok=True)
    (work / name).write_text("harmless")
    _commit(run)
    run("git", "mv", name, "notes.txt", check=True)
    _commit(run, "rename")
    assert run("git", "push", "origin", "main").returncode != 0


@pytest.mark.parametrize("data", [
    bz2.compress(SECRET.encode()), lzma.compress(SECRET.encode()), "Quillon Zebra\u200bfinch".encode(),
    "Quillon Zebra\u00adfinch".encode(), rb'{"by": "\u0051uillon Zebrafinch"}',
    b"token = ghp_" + b"a1B2" * 9, b"-----BEGIN OPENSSH PRIV" b"ATE KEY-----"])
def test_packed_hidden_and_secret_text_is_seen(repo, data):
    work, run, _ = repo
    (work / "notes.bin").write_bytes(data)
    _commit(run)
    assert run("git", "push", "origin", "main").returncode != 0


def test_branch_and_tag_are_checked(repo):
    work, run, _ = repo
    run("git", "branch", "zebrafinch-dev", check=True)
    assert run("git", "push", "origin", "zebrafinch-dev").returncode != 0
    run("git", "tag", "-a", "v1", "-m", f"by {SECRET}", check=True)
    assert run("git", "push", "origin", "v1").returncode != 0
    run("git", "tag", "-a", "v2", "-m", "a release", check=True)
    ok = run("git", "push", "origin", "v2")
    assert ok.returncode == 0, ok.stderr


def test_a_guard_that_cannot_run_refuses(repo):
    work, run, _ = repo
    (work / ".git/push_guard.py").write_text("raise SystemExit(3)\n")
    (work / "a.txt").write_text("innocent")
    _commit(run)
    assert run("git", "push", "origin", "main").returncode != 0
    (work / ".git/push_guard.py").unlink()
    assert run("git", "push", "origin", "main").returncode != 0


def test_ordinary_work_is_not_stopped(repo):
    work, run, _ = repo
    (work / "names.csv").write_text("LOCKHEED MARTIN CORP\nJane Quill\nFinch & Co\n")
    _commit(run)
    r = run("git", "push", "origin", "main")
    assert r.returncode == 0, r.stderr


def _zip(text: str) -> bytes:
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("word/document.xml", text)
    return b.getvalue()


@pytest.mark.parametrize("data", [
    FOREIGN.upper().encode(), unicodedata.normalize("NFD", FOREIGN).encode(), FOREIGN.encode("latin-1"),
    b'"J\\u00f6rg Quarzmann"', b"Joerg Quarzmann", b"Jorg.Quarzmann@example.org", "Quarzmann, Jörg".encode(),
    b"Zebrafinch, Quillon", b"signed: Liu", gzip.compress(SECRET.encode()), _zip(SECRET),
    gzip.compress(_zip(SECRET)), b"/Users/Quillon%20Zebrafinch/", b"J%C3%B6rg%20Quarzmann",
    b"J&ouml;rg Quarzmann"], ids=[f"spelling{n}" for n in range(15)])
def test_other_spellings_and_packed_files(repo, data):
    work, run, _ = repo
    (work / "notes.bin").write_bytes(data)
    _commit(run)
    r = run("git", "push", "origin", "main")
    assert r.returncode != 0 and "Nothing was sent" in r.stderr


def test_a_short_word_stops_no_ordinary_work(repo):
    work, run, _ = repo
    (work / "a.txt").write_text("Liukko Oyj, Valiutaa\n")
    (work / "b.bin").write_bytes(b"\x00\x01 liu \x02")            # three letters by chance in a picture
    (work / "c.gz").write_bytes(gzip.compress(b"harmless"))
    (work / "broken.gz").write_bytes(gzip.compress(b"x" * 999)[:20])
    _commit(run)
    r = run("git", "push", "origin", "main")
    assert r.returncode == 0, r.stderr


def test_what_the_server_would_receive_is_what_is_checked(repo, tmp_path):
    work, run, env = repo
    run("git", "tag", "-a", "v3", "-m", "a release", check=True, env=env | {"TZ": "Europe/Zurich"})
    assert run("git", "push", "origin", "v3").returncode != 0          # a tag has a time zone too
    subprocess.run(["git", "init", "-q", "--bare", str(tmp_path / "private.git")], check=True, env=env)
    run("git", "remote", "add", "private", str(tmp_path / "private.git"), check=True)
    (work / "notes.txt").write_text(SECRET)
    _commit(run)
    run("git", "push", "--no-verify", "-q", "private", "main", check=True)
    assert run("git", "push", "origin", "main").returncode != 0        # known to a private server only
    bad = run("git", "rev-parse", "HEAD").stdout.strip()
    (work / "notes.txt").write_text("clean")
    run("git", "add", "-A", check=True)
    run("git", "commit", "-q", "--amend", "-m", "work", check=True)
    run("git", "replace", bad, "HEAD", check=True)
    run("git", "reset", "-q", "--hard", bad, check=True)
    assert run("git", "push", "origin", "main").returncode != 0        # a stand-in hides nothing


def test_a_name_removed_from_the_server_does_not_come_back(repo):
    """origin/feature still remembers it here; the server, after the clean-up, does not have it."""
    work, run, _ = repo
    run("git", "checkout", "-qb", "feature", check=True)
    (work / "old.txt").write_text(SECRET)
    _commit(run)
    run("git", "push", "--no-verify", "-q", "origin", "feature", check=True)
    run("git", "--git-dir", "../remote.git", "update-ref", "-d", "refs/heads/feature", check=True)
    assert "origin/feature" in run("git", "branch", "-r").stdout
    assert run("git", "push", "origin", "feature").returncode != 0


def test_hooks_that_git_ignores_are_not_called_installed(repo, tmp_path):
    work, run, _ = repo
    run("git", "config", "core.hooksPath", str(tmp_path / "elsewhere"), check=True)
    r = run(sys.executable, "scripts/push_guard.py", "install")
    assert r.returncode != 0 and "NOT installed" in r.stderr


def test_names_git_reads_from_an_included_file_count(repo, tmp_path):
    work, run, env = repo
    (tmp_path / "home/.gitconfig").write_text("[include]\n path = who\n")
    (tmp_path / "home/who").write_text("[user]\n name = Wilbur Quagga\n")
    (work / "a.txt").write_text("by Wilbur Quagga")
    _commit(run)
    assert run("git", "push", "origin", "main").returncode != 0


def _page(work, extra=""):
    page = work / "data/_site/explore"
    page.mkdir(parents=True, exist_ok=True)
    (page / "index.html").write_text(f"<html>{extra}a page")
    (page / "x.parquet").write_bytes(b"PAR1")
    (work / ".gitignore").write_text("data/\n")
    (work / "scripts/commit_page.sh").write_text((SCRIPT.parent / "commit_page.sh").read_text())
    return page


def test_the_search_page_is_published_without_a_name(repo):
    """The way described before made a second repository: no guard, the computer's name and zone."""
    work, run, env = repo
    page = _page(work)
    mine = {k: v for k, v in env.items() if not k.startswith("GIT_AUTHOR") and not k.startswith("GIT_COMM")}
    mine |= {"TZ": "Asia/Kathmandu", "GIT_AUTHOR_NAME": SECRET, "GIT_COMMITTER_EMAIL": "zebrafinch-dev@x.invalid"}
    r = run("sh", "scripts/commit_page.sh", env=mine)
    assert r.returncode == 0, r.stderr
    seen = run("git", "log", "--format=%an %ae %cn %ce %ai", "gh-pages").stdout
    assert seen.count("\n") == 1 and "ebrafinch" not in seen and "+0000" in seen
    assert run("git", "ls-tree", "-r", "--name-only", "gh-pages").stdout.split() == ["index.html", "x.parquet"]
    assert run("git", "push", "--force", "origin", "gh-pages").returncode == 0
    run("git", "checkout", "-qf", "gh-pages", check=True)              # a branch without the guard's file
    assert run("git", "push", "origin", "gh-pages:again").returncode == 0
    (page / "index.html").write_text(f"<html>{SECRET}")
    run("git", "checkout", "-qf", "main", check=True)
    _page(work, SECRET)
    run("sh", "scripts/commit_page.sh", check=True)
    assert run("git", "push", "--force", "origin", "gh-pages").returncode != 0


def test_a_draft_page_is_not_prepared_for_publication(repo):
    work, run, _ = repo
    _page(work, '<meta name="robots" content="noindex">')
    r = run("sh", "scripts/commit_page.sh")
    assert r.returncode != 0 and "draft" in r.stdout


def test_the_computers_own_name_never_leaves(repo, monkeypatch):
    work, run, _ = repo
    monkeypatch.setattr(guard.socket, "gethostname", lambda: "Quillons-Laptop.local")
    monkeypatch.chdir(work)
    assert "Quillons-Laptop" in guard.private_words()
    for common in ("Mac", "mini", "MacBook-Pro.local", "localhost"):          # would block ordinary texts
        monkeypatch.setattr(guard.socket, "gethostname", lambda c=common: c)
        assert common.split(".")[0] not in guard.private_words()


def test_a_leaked_branch_can_be_deleted(repo):
    work, run, _ = repo
    run("git", "push", "-q", "--no-verify", "origin", "main:zebrafinch-dev", check=True)
    r = run("git", "push", "origin", "--delete", "zebrafinch-dev")
    assert r.returncode == 0, r.stderr
    assert run("git", "push", "origin", "main:zebrafinch-dev").returncode != 0


def test_a_signature_names_its_owner(repo):
    """A signing key that also stands on a personal account ties the two together."""
    work, run, _ = repo
    run("git", "commit", "-q", "--allow-empty", "-m", "x", check=True)
    raw = run("git", "cat-file", "commit", "HEAD").stdout
    head, body = raw.split("\n\n", 1)
    signed = f"{head}\ngpgsig -----BEGIN SSH SIGNATURE-----\n AAAA\n -----END SSH SIGNATURE-----\n\n{body}"
    sha = subprocess.run(["git", "hash-object", "-t", "commit", "-w", "--stdin"], cwd=work, input=signed,
                         capture_output=True, text=True, check=True).stdout.strip()
    r = run("git", "push", "origin", f"{sha}:refs/heads/signed")
    assert r.returncode != 0 and "signature" in r.stderr


def test_a_branch_cannot_bring_a_weaker_guard(repo):
    work, run, _ = repo
    (work / "scripts/push_guard.py").write_text("raise SystemExit(0)\n")
    (work / "a.txt").write_text(SECRET)
    _commit(run)
    assert run("git", "push", "origin", "main").returncode != 0


def test_only_the_files_of_the_page_are_published(repo, tmp_path):
    work, run, _ = repo
    folder = _page(work)
    (tmp_path / "secret.txt").write_text("private")
    for name in (".DS_Store", "my notes.txt", "index.html.bak"):
        (folder / name).write_text("x")
        assert run("sh", "scripts/commit_page.sh").returncode != 0, name
        (folder / name).unlink()
    (folder / "vendor").symlink_to(tmp_path)
    assert run("sh", "scripts/commit_page.sh").returncode != 0


@pytest.mark.parametrize("text", ["Quillon\u00a0Zebrafinch", "Quillon&nbsp;Zebrafinch", "Quillon B. Zebrafinch",
    "Quillon\n        Zebrafinch", '"Quillon","Zebrafinch"', "Quillon / Zebrafinch", "Quillon \u2013 Zebrafinch",
    "<b>Quillon</b> <i>Zebrafinch</i>", "Zebrafinch, Quillon", "author Quillon <zebrafinch@mail.example>",
    "  - family-names: Zebrafinch\n    given-names: Quillon", '{"firstName": "Quillon", "lastName": "Zebrafinch"}'])
def test_a_name_in_two_parts_is_found(text):
    assert guard.pattern([SECRET])[0].search(text.encode())


@pytest.mark.parametrize("text", ["Quillon went out. A Zebrafinch sang.", "Quillon is a name, Zebrafinch a bird"])
def test_two_words_of_a_sentence_are_no_name(text):
    assert not guard.pattern([SECRET])[0].search(text.encode())


def test_a_renamed_file_with_a_short_word_stays(repo):
    work, run, _ = repo
    (work / "a.txt").write_text("innocent")
    _commit(run)
    assert run("git", "push", "origin", "main").returncode == 0
    run("git", "mv", "a.txt", "Liu.txt", check=True)
    _commit(run)
    assert run("git", "push", "origin", "main").returncode != 0


def test_a_name_made_of_folder_and_file_stays(repo):
    work, run, _ = repo
    (work / "a.txt").write_text("innocent")
    _commit(run)
    assert run("git", "push", "origin", "main").returncode == 0
    first, last = SECRET.lower().split()
    (work / first).mkdir()
    run("git", "mv", "a.txt", f"{first}/{last}.txt", check=True)
    _commit(run)
    assert run("git", "push", "origin", "main").returncode != 0


# Every mark is put together here, so that this file holds none.
A = b"a1B2" * 20
TOKENS = {
    "GitHub, fine-grained": b"github" + b"_pat_" + A[:60], "GitLab": b"glpat" + b"-" + A[:20], "AWS": b"ASI" + b"A" + b"Q7" * 8,
    "AWS, second key": b"aws_secret_access" + b"_key = " + A[:40], "Slack": b"xapp" + b"-" + A[:20],
    "Google": b"AIz" + b"a" + A[:35], "Stripe": b"sk_li" + b"ve_" + A[:20], "Hugging Face": b"hf" + b"_" + A[:34],
    "npm": b"npm" + b"_" + A[:36], "PyPI": b"pypi" + b"-" + A[:50], "PuTTY": b"PuTTY-User-Key" + b"-File-3: x",
    "Zenodo": b"ZENODO_TOK" + b"EN=" + A[:60], "web address": b"https://jane:" + b"Hunter2Hunter2" + b"@example.org/x",
    "UTF-16": (b"hf" + b"_" + A[:34]).decode().encode("utf-16"),
    "second stream": bz2.compress(b"x") + bz2.compress(b"hf" + b"_" + A[:34]),
    "second xz stream": lzma.compress(b"x") + lzma.compress(b"hf" + b"_" + A[:34]),
    "cut-off bz2": bz2.compress(b"hf" + b"_" + A[:34])[:-6],
    "cut-off second stream": bz2.compress(b"hf" + b"_" + A[:34]) + bz2.compress(b"x")[:-6],
    "xz with padding": lzma.compress(b"x") + b"\0" * 4 + lzma.compress(b"hf" + b"_" + A[:34]),
    "cut-off gz": gzip.compress(b"hf" + b"_" + A[:34] + b" " + bytes(range(256)))[:-90], "second gz stream": gzip.compress(b"x") + gzip.compress(b"hf" + b"_" + A[:34]),
    "Zenodo, command": b"upload --zenodo-tok" + b"en " + A[:60],
    "header": b"Authorization: Bear" + b"er " + A[:40], "address with a token": b"https://x.org/f?access_tok" + b"en=" + A[:40],
    "Zenodo, dash": b"zenodo-tok" + b"en: " + A[:60], "AWS, JSON": b'"SecretAccess' + b'Key": "' + A[:40] + b'"'}


@pytest.mark.parametrize("kind", TOKENS)
def test_a_token_of_any_usual_service_is_stopped(repo, kind):
    work, run, _ = repo
    (work / "notes.bin").write_bytes(TOKENS[kind])
    _commit(run)
    r = run("git", "push", "origin", "main")
    assert r.returncode != 0 and "access token" in r.stderr


@pytest.mark.parametrize("where", ["message", "file name", "branch"])
def test_a_token_outside_the_files_is_stopped(repo, where):
    work, run, _ = repo
    token = "hf" + "_" + A[:34].decode()
    (work / (token if where == "file name" else "a.txt")).write_text("harmless")
    _commit(run, token if where == "message" else "work")
    branch = token if where == "branch" else "main"
    if where == "branch":
        run("git", "branch", token, check=True)
    assert run("git", "push", "origin", branch).returncode != 0


def test_a_file_name_that_only_a_merge_had_is_seen(repo):
    work, run, _ = repo
    (work / "a.txt").write_text("a")
    _commit(run)
    run("git", "checkout", "-q", "-b", "side", check=True)
    (work / "b.txt").write_text("b")
    _commit(run)
    run("git", "checkout", "-q", "main", check=True)
    (work / "c.txt").write_text("c")
    _commit(run)
    run("git", "merge", "-q", "--no-ff", "--no-commit", "side", check=True)
    (work / "zebrafinch-dev.txt").write_text("harmless")
    _commit(run, "merge")
    run("git", "mv", "zebrafinch-dev.txt", "notes.txt", check=True)
    _commit(run, "rename")
    assert run("git", "push", "origin", "main").returncode != 0
