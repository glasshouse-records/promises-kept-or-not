#!/usr/bin/env python3
"""Stops a `git push` that would reveal who runs this project.

    python3 scripts/push_guard.py install     # once per clone; keeps an older hook as pre-push.old
    python3 scripts/push_guard.py check       # what would a push of this branch reveal?

Git calls it before every push. It looks through everything new: file contents (binary files
too), file names, commit messages, authors, tags and branch names. It searches for this
computer's login and full name, the names and addresses in Git's settings for this user, and
every line of the private list <git folder>/private-words (add an old user name there). Commits
must carry the time zone +0000. If anything goes wrong while checking, the push is refused.
"""

from __future__ import annotations

import getpass
import os
import pwd
import re
import subprocess
import sys
from pathlib import Path

ZERO = "0" * 40


def git(*args: str, data: bytes | None = None) -> bytes:
    return subprocess.run(["git", *args], input=data, check=True, capture_output=True).stdout


def git_dir() -> Path:
    return Path(git("rev-parse", "--path-format=absolute", "--git-common-dir").decode().strip())


def private_words() -> list[str]:
    """Never printed: a refusal names the place, not the word."""
    words = {getpass.getuser(), pwd.getpwuid(os.getuid()).pw_gecos.split(",")[0]}
    for key in ("user.name", "user.email"):
        got = subprocess.run(["git", "config", "--global", "--get-all", key], capture_output=True,
                             text=True)
        words |= set(got.stdout.splitlines())
    extra = git_dir() / "private-words"
    if extra.is_file():
        words |= set(extra.read_text().splitlines())
    public = {"glasshouse", "root", "runner"}
    return sorted(w.strip() for w in words
                  if len(w.strip()) >= 4 and w.strip().lower() not in public)


def pattern(words: list[str]) -> re.Pattern:
    """Any case; any or no separator between the parts of a name; also as UTF-16 text."""
    alts = []
    for w in words:
        parts = [p for p in re.split(r"[\s._-]+", w.lower()) if p]
        alts.append(rb"[\s._+%-]{0,3}".join(re.escape(p.encode()) for p in parts))
        alts += [re.escape(w.lower().encode(enc)) for enc in ("utf-16-le", "utf-16-be")]
    return re.compile(b"|".join(alts), re.IGNORECASE)


def problems(refs: list[tuple[str, str]], words: list[str]) -> list[str]:
    """refs: (name, object id). What a push of them would reveal, without quoting it."""
    if not words:
        return ["no private words known: nothing could be checked"]
    rx, out = pattern(words), []
    tips = [sha for _, sha in refs if sha != ZERO]
    out += [f"branch or tag name {i + 1}" for i, (name, _) in enumerate(refs)
            if rx.search(name.encode())]
    if not tips:
        return out
    listed = git("rev-list", "--objects", *tips, "--not", "--remotes").splitlines()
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
        if rx.search(body) or rx.search(names.get(sha, b"")):
            out.append(f"{where} contains a private word")
        if kind == b"commit":
            head = body.split(b"\n\n", 1)[0]
            zones = re.findall(rb"^(?:author|committer) .* ([+-]\d{4})$", head, re.M)
            if set(zones) - {b"+0000"}:
                out.append(f"{where} carries a local time zone")
    return out


def install() -> None:
    hook = git_dir() / "hooks" / "pre-push"
    text = ('#!/bin/sh\n# Glasshouse push guard. No guard, no push.\n'
            'exec python3 "$(git rev-parse --show-toplevel)/scripts/push_guard.py" hook\n')
    if hook.is_file() and hook.read_text() != text:
        hook.replace(hook.with_name("pre-push.old"))
    hook.parent.mkdir(exist_ok=True)
    hook.write_text(text)
    hook.chmod(0o755)
    print(f"installed. {len(private_words())} private words known on this computer")


def main(argv: list[str]) -> int:
    mode = argv[0] if argv else "check"
    if mode == "install":
        install()
        return 0
    try:
        if mode == "hook":
            lines = [ln.split() for ln in sys.stdin.read().splitlines() if ln.strip()]
            refs = [(f"{ln[0]} {ln[2]}", ln[1]) for ln in lines]
        else:
            refs = [(git("rev-parse", "--abbrev-ref", "HEAD").decode().strip(),
                     git("rev-parse", "HEAD").decode().strip())]
        found = problems(refs, private_words())
    except Exception as exc:                       # an unchecked push is a refused push
        found = [f"the check itself failed ({type(exc).__name__})"]
    for f in found[:20]:
        print(f"push guard: {f}", file=sys.stderr)
    if found:
        print("push guard: refused. Nothing was sent.", file=sys.stderr)
    return 1 if found else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
