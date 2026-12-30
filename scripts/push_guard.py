#!/usr/bin/env python3
"""Stops a `git push` that would reveal who runs this project.

    python3 scripts/push_guard.py install     # once per clone; keeps an older hook as pre-push.old
    python3 scripts/push_guard.py check       # what would a push of this branch reveal?

Git calls it before every push. It asks the server what it already has and looks through everything
else: file contents (binary files too, and what is inside .gz, .bz2, .xz, .zip and Office files; not inside
pictures, PDFs, parquet, base64 and other packings), file names, commit messages, authors, tags and branch names. It searches for this computer's login, full name and own name, the names and addresses in
Git's settings for this user, and every line of the private list <git folder>/private-words: add old
user names there, and the first name or surname alone, unless it is a common word or part of company
names (it would then stop every push; `check` shows that). It refuses access tokens and
private keys of the usual kinds. Commits and tags
must carry the time zone +0000 and no signature: a signing key names its owner. If anything goes wrong while checking, the push is refused.
"""

from __future__ import annotations

import bz2
import getpass
import gzip
import html
import io
import lzma
import os
import pwd
import re
import socket
import subprocess
import sys
import unicodedata
import zipfile
import zlib
from pathlib import Path
from urllib.parse import unquote_to_bytes

ZERO = "0" * 40
UNPACKED_MAX = 300_000_000       # a bigger packed file is refused, not skipped
os.environ["GIT_NO_REPLACE_OBJECTS"] = "1"      # look at what is sent, not at a local stand-in


# Tokens of the usual services, passwords inside a web address, and private keys. The keys' words are cut in two here so
# that this file is not one of them.
SECRETS = re.compile(
    rb"gh[pousr]_[A-Za-z0-9]{36}|github_pat_[A-Za-z0-9_]{60}|glpat-[A-Za-z0-9_-]{20}"
    rb"|A[KS]IA[0-9A-Z]{16}|xox[abprs]-[0-9A-Za-z-]{20}|xapp-[0-9A-Za-z-]{20}|AIza[0-9A-Za-z_-]{35}"
    rb"|sk-(?:ant-|proj-)?[A-Za-z0-9_-]{40}|[sr]k_live_[0-9A-Za-z]{20}|hf_[A-Za-z0-9]{30}|npm_[A-Za-z0-9]{36}"
    rb"|pypi-[A-Za-z0-9_-]{50}|PuTTY-User-Key-F" rb"ile|-----BEGIN [A-Z ]*PRIV" rb"ATE KEY"
    # Zenodo's tokens and the second AWS key have no mark of their own: the name beside them says what they are.
    rb"|(?i:zenodo[\w-]{0,20}|aws_secret_access_key|secretaccesskey)[\"'\s]{0,3}[:=][\s\"']{0,3}[A-Za-z0-9/+]{40}"
    rb"|(?i:access_token=|\bbearer\s{1,3})[A-Za-z0-9._/+-]{30}"
    rb"|(?i:https?)://[^\s/:@\"'<>{}$]{1,64}:[^\s/:@\"'<>{}$]{8,}@")
# Signs nobody sees: soft hyphen, zero-width space and joiners, direction marks, byte-order mark.
_UNSEEN = re.compile("[\u00ad\u200b-\u200f\u202a-\u202e\u2060-\u2064\ufeff]")


def git(*args: str, data: bytes | None = None) -> bytes:
    return subprocess.run(["git", *args], input=data, check=True, capture_output=True).stdout


def git_dir() -> Path:
    return Path(git("rev-parse", "--path-format=absolute", "--git-common-dir").decode().strip())


def private_words() -> list[str]:
    """Never printed: a refusal names the place, not the word."""
    words = {getpass.getuser(), pwd.getpwuid(os.getuid()).pw_gecos.split(",")[0]}
    host = socket.gethostname().split(".")[0]
    if len(host) >= 6 and not re.fullmatch(r"(?i)(i?mac|macbook|laptop|computer|localhost)[a-z0-9-]*", host):
        words.add(host)
    for key in ("user.name", "user.email"):
        for where in (["--global", "--includes"], []):
            got = subprocess.run(["git", "config", *where, "--get-all", key], capture_output=True, text=True)
            words |= set(got.stdout.splitlines())
            words |= {w.split("@")[0] for w in got.stdout.splitlines() if len(w.split("@")[0]) >= 6 and "@" in w}
    extra = git_dir() / "private-words"
    if extra.is_file():
        words |= set(extra.read_text().splitlines())
    public = {"glasshouse", "records@glasshouse.invalid", "root", "runner", "records", "noreply"}
    return sorted(w.strip() for w in words
                  if len(w.strip()) >= 3 and w.strip().lower() not in public)


def spellings(word: str) -> set[bytes]:
    """The word as bytes in every way it is commonly written: composed and decomposed letters,
    capitals, old encodings, JSON, and without its accents (ö as o or oe)."""
    german = word.translate(str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss",
                                           "Ä": "Ae", "Ö": "Oe", "Ü": "Ue"}))
    plain = "".join(c for c in unicodedata.normalize("NFD", word) if not unicodedata.combining(c))
    out = set()
    for w in {word, german, plain}:
        for form in {unicodedata.normalize(f, x) for f in ("NFC", "NFD") for x in (w, w.lower(), w.upper(), w.title())}:
            out |= {form.encode(e) for e in ("utf-8", "utf-16-le", "utf-16-be")}
            out |= {form.encode("latin-1", "ignore"), form.encode("ascii", "backslashreplace").replace(b"\\x", b"\\u00")}
    return {w for w in out if len(w) >= 3}


# Between a first and a last name: spaces, signs, tags, &nbsp;, the label of the next field, an initial.
_BETWEEN = (rb"(?:&[a-z]{2,6};|&#x?[0-9a-f]{2,5};|<[^<>]{1,60}>|%[0-9a-f]{2}|(?:family|given|first|last)[-_ ]?names?"
            rb"|[^a-z0-9&%])"
            rb"{0,12}(?:(?<=[^a-z0-9])[a-z](?:\.\s?|\s))?")


def pattern(words: list[str]) -> tuple[re.Pattern, re.Pattern | None]:
    """(what to find anywhere, short words to find only as whole words in text). Any case; first
    and last name in either order, with any or no separator."""
    long, short = set(), set()
    for w in words:
        parts = [p for p in re.split(r"[\s._-]+", w) if p]
        if len(w) < 4:
            short |= spellings(w)
            continue
        long |= {re.escape(x) for x in spellings(w)}
        sides = [b"(?:" + b"|".join(sorted(map(re.escape, spellings(p)), key=len, reverse=True)) + b")"
                 for p in parts if spellings(p)]
        if len(sides) == len(parts) > 1:
            long |= {_BETWEEN.join(s) for s in (sides, [sides[-1], *sides[:-1]])}
        elif len(parts) > 1:
            long.add(rb"[\s._+%-]{0,3}".join(re.escape(p.encode()) for p in parts))
    return (re.compile(b"|".join(sorted(long)) or b"(?!)", re.IGNORECASE),
            re.compile(rb"(?<![a-z\x80-\xff])(?:" + b"|".join(map(re.escape, sorted(short)))
                       + rb")(?![a-z\x80-\xff])", re.IGNORECASE) if short else None)


def streams(new, body: bytes) -> bytes:
    """What can be read of a packed file: all its streams, also one that is cut off."""
    out, size = [], 0
    while body and size < UNPACKED_MAX:
        try:
            out.append((one := new()).decompress(body, UNPACKED_MAX - size))
        except (OSError, EOFError, lzma.LZMAError):
            break
        size += len(out[-1])
        if not one.eof:
            break
        body = one.unused_data.lstrip(b"\0")
    return b"".join(out)


def layers(body: bytes, depth: int = 3) -> list[bytes]:
    """The object itself and, if it is a packed file, what is inside. A damaged one is only itself."""
    out = [body]
    if b"%" in body and b"\0" not in body:                      # Jane%20Doe, J%C3%B6rg
        out.append(unquote_to_bytes(body))
    if b"&" in body and b"\0" not in body:                      # J&ouml;rg
        out.append(html.unescape(body.decode("utf-8", "replace")).encode())
    if b"\\u" in body and b"\0" not in body:                    # \\u004aane in JSON
        out.append(re.sub(rb"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m[1], 16)).encode("utf-8", "replace"), body))
    if any(x in body for x in (b"\xc2\xad", b"\xe2\x80", b"\xe2\x81", b"\xef\xbb\xbf")):
        out.append(_UNSEEN.sub("", body.decode("utf-8", "replace")).encode())
    try:
        if body[:3] == b"BZh" or body[:6] == b"\xfd7zXZ\0":           # such a file may hold several streams
            inside = [streams(bz2.BZ2Decompressor if body[:3] == b"BZh" else lzma.LZMADecompressor, body)]
        elif body[:2] == b"\x1f\x8b":
            inside = [gzip.GzipFile(fileobj=io.BytesIO(body)).read(UNPACKED_MAX)]
        elif body[:4] == b"PK\x03\x04":
            z = zipfile.ZipFile(io.BytesIO(body))
            if sum(i.file_size for i in z.infolist()) >= UNPACKED_MAX:
                raise ValueError("too big to unpack")
            inside = [x for i in z.infolist() for x in (i.filename.encode(), z.read(i))]
        else:
            return out
    except (OSError, EOFError, zlib.error, lzma.LZMAError, zipfile.BadZipFile, RuntimeError):
        return out
    if any(len(x) >= UNPACKED_MAX for x in inside):
        raise ValueError("too big to unpack")
    return out + ([y for x in inside for y in layers(x, depth - 1)] if depth else inside)


def on_server(remote: str) -> list[str]:
    """What this very server says it has now. The local origin/* only remember what it once had:
    after a name was removed there, they would let it through again. No answer: all is checked."""
    asked = subprocess.run(["git", "ls-remote", remote], capture_output=True, text=True,
                           env={**os.environ, "GIT_TERMINAL_PROMPT": "0"}) if remote else None
    if asked is None or asked.returncode:
        return []
    tips = {ln.split()[0] for ln in asked.stdout.splitlines() if ln.strip()}
    return [t for t in sorted(tips) if not subprocess.run(["git", "cat-file", "-e", t], capture_output=True).returncode]


def problems(refs: list[tuple[str, str]], words: list[str], remote: str = "") -> list[str]:
    """refs: (name, object id). What a push of them to `remote` would reveal, without quoting it."""
    if not words:
        return ["no private words known: nothing could be checked"]
    (rx, short), out = pattern(words), []

    def private(text: bytes) -> bool:
        return bool(rx.search(text) or short and b"\0" not in text and short.search(text))

    def secret(text: bytes) -> bool:
        return bool(SECRETS.search(text) or b"\0" in text and SECRETS.search(text.replace(b"\0", b"")))    # UTF-16

    def tree_names(body: bytes) -> bytes:
        return re.sub(rb"\0.{20}", b"\n", body, flags=re.DOTALL)
    tips = [sha for _, sha in refs if sha != ZERO]
    out += [f"a file path in {t[:10]}" for t in tips            # also of a file that only moved
            if any(private(x) for x in git("ls-tree", "-r", "-z", "--name-only", t).split(b"\0"))]
    out += [f"branch or tag name {i + 1}" for i, (name, sha) in enumerate(refs)
            if sha != ZERO and (private(name.encode()) or secret(name.encode()))]          # a leaked branch can be deleted
    if not tips:
        return out
    known = ["--not", *had] if (had := on_server(remote)) else []
    # Every path of every commit that is sent: `rev-list` below names a renamed file only as it is now.
    paths = git("log", "--format=", "--name-only", "--no-renames", "-m", "-z", *tips, *known).split(b"\0")
    if any(private(p) or secret(p) for p in set(paths)):
        out.append("a file path in an earlier commit")
    listed = git("rev-list", "--objects", *tips, *known).splitlines()
    ids = [ln.split(b" ", 1)[0] for ln in listed]
    names = {ln.split(b" ", 1)[0]: ln.split(b" ", 1)[1] for ln in listed if b" " in ln}
    ids += [t.encode() for t in tips if t.encode() not in set(ids)]      # annotated tags
    blob = git("cat-file", "--batch", data=b"\n".join(ids) + b"\n") if ids else b""
    at = 0
    for _ in ids:
        end = blob.index(b"\n", at)
        sha, kind, size = blob[at:end].split(b" ")
        body = blob[end + 1:end + 1 + int(size)]
        at = end + 2 + int(size)
        where = f"{kind.decode()} {sha[:10].decode()}"
        if kind == b"blob":
            where = f"file object {sha[:10].decode()}"
        if private(names.get(sha, b"")) or kind == b"tree" and private(tree_names(body)) or any(private(x) for x in layers(body)):
            out.append(f"{where} contains a private word")
        if kind != b"tree" and any(secret(x) for x in layers(body)):
            out.append(f"{where} contains an access token or a private key")
        if kind in (b"commit", b"tag"):
            head = body.split(b"\n\n", 1)[0]
            zones = re.findall(rb"^ ?(?:author|committer|tagger) .* ([+-]\d{4})$", head, re.M)
            if set(zones) - {b"+0000"}:
                out.append(f"{where} carries a local time zone")
            by_github = re.search(rb"^committer GitHub <noreply@github\.com> ", head, re.M)
            if re.search(rb"^(?:gpgsig(?:-sha256)? | )?-----BEGIN [A-Z ]+ SIGNATURE", body, re.M) and not by_github:
                out.append(f"{where} carries a signature, which names its key")
    return out


HOOK = ('#!/bin/sh\n# Glasshouse push guard. No guard, no push.\n'
        'exec python3 "$(git rev-parse --path-format=absolute --git-common-dir)/push_guard.py" hook "$2"\n')


def hook_path() -> Path:
    return Path(git("rev-parse", "--path-format=absolute", "--git-path", "hooks").decode().strip()) / "pre-push"


def fault() -> str:
    """Why a push from this clone would not be checked by this very guard ('' = it would)."""
    hook, copy = hook_path(), git_dir() / "push_guard.py"
    if not hook.is_file() or hook.read_text(errors="replace") != HOOK or not os.access(hook, os.X_OK):
        return "pushes are not checked for the owner's name"
    if not copy.is_file() or copy.read_bytes() != Path(__file__).read_bytes():
        return "the installed push guard is not the one of this version"
    return ""


def install() -> None:
    home = git_dir()
    hook = hook_path()
    if home not in hook.parents:
        raise SystemExit("NOT installed: Git's setting core.hooksPath makes this clone ignore its own hooks. "
                         "Remove it with: git config --unset core.hooksPath (or --global --unset)")
    # Only this copy counts: a branch without the file, or with an older one, changes nothing.
    # After a change here: install again (`glasshouse doctor` reminds you).
    copy = home / "push_guard.py"
    copy.write_text(Path(__file__).read_text())
    if hook.is_file() and "Glasshouse push guard" not in hook.read_text():
        hook.replace(hook.with_name("pre-push.old"))
    hook.parent.mkdir(exist_ok=True)
    hook.write_text(HOOK)
    hook.chmod(0o755)
    print(f"installed. {len(private_words())} private words known on this computer. A full name does not cover "
          f"its parts alone: write any old user name, and a first name or surname that is rare, into "
          f"{home / 'private-words'}, one per line (3 letters or more). Then run `check`: a name that also "
          "occurs in company names stops every push, leave it out")


def main(argv: list[str]) -> int:
    mode = argv[0] if argv else "check"
    if mode == "install":
        install()
        return 0
    if mode == "fault":
        print(fault())
        return 0
    try:
        if mode == "hook":
            lines = [ln.split() for ln in sys.stdin.read().splitlines() if ln.strip()]
            refs = [(f"{ln[0]} {ln[2]}", ln[1]) for ln in lines]
            remote = argv[1] if len(argv) > 1 else ""
        else:
            refs = [(git("rev-parse", "--abbrev-ref", "HEAD").decode().strip(),
                     git("rev-parse", "HEAD").decode().strip())]
            remote = "origin"
            if off := fault():
                print(f"push guard: {off}. Run: python3 scripts/push_guard.py install", file=sys.stderr)
                return 1
        found = problems(refs, private_words(), remote)
    except Exception as exc:                       # an unchecked push is a refused push
        found = [f"the check itself failed ({type(exc).__name__})"]
    for f in found[:20]:
        print(f"push guard: {f}", file=sys.stderr)
    if found:
        print("push guard: refused. Nothing was sent.", file=sys.stderr)
    return 1 if found else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
