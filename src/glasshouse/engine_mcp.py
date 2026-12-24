"""MCP servers for the agents that investigate, read-only on the records.

    python -m glasshouse.engine_mcp writer      # questions + file_story
    python -m glasshouse.engine_mcp reviewer    # questions + read_story + file_review

Two servers, so that the agent that writes a story cannot also pass it. The databases are
opened mode=ro; the only files written are data/desk/<slug>/. Nothing here can publish,
send, run a command or open a web page, and an agent that has only these tools cannot either.
"""

from __future__ import annotations

import functools
import inspect
import json
import os
import sys

from . import engine, story


class EngineHandle:
    """Holds the Engine and reopens it when `engine build` replaces engine.db
    (a new inode), so a long-lived server never serves a deleted file."""

    def __init__(self, engine_path=engine.ENGINE_PATH, ledger_path=engine.DB_PATH):
        self._paths = (engine_path, ledger_path)
        self._eng = None
        self._sig = None

    def _stat(self):
        st = os.stat(self._paths[0])
        return (st.st_ino, st.st_mtime_ns, st.st_size)

    def current(self) -> engine.Engine:
        sig = self._stat()  # one stat per call
        if self._eng is None or sig != self._sig:
            old = self._eng
            self._eng = engine.Engine(*self._paths)
            self._sig = sig
            if old is not None:
                old.db.close()
                old.ledger.close()
        return self._eng


def make_server(role: str, handle: EngineHandle):
    from mcp.server.fastmcp import FastMCP

    mcp = FastMCP(f"glasshouse-{role}")
    asked = {"n": 0}

    def bind(name: str):
        method = getattr(engine.Engine, name)

        @functools.wraps(method)
        def tool(*args, **kwargs):
            asked["n"] += 1
            return getattr(handle.current(), name)(*args, **kwargs)
        sig = inspect.signature(method)         # advertised without `self`
        tool.__signature__ = sig.replace(parameters=list(sig.parameters.values())[1:])
        return tool

    for name in engine.TOOLS:
        mcp.tool(name=name)(bind(name))

    def file_story(plan_json: str) -> str:
        """Check a story plan (format: call story_format) and get the text the program writes
        from it, or what is wrong with the plan. File again under the same slug to change it."""
        return json.dumps(story.file_story(json.loads(plan_json), handle.current(), asked["n"]),
                          ensure_ascii=False)

    def story_format() -> str:
        """The plan format, the fact types with their keys, and the subjects."""
        return json.dumps({"about": story.__doc__, "facts": {k: sorted(v) for k, v in
                           story.FACTS.items()}, "optional": sorted(story.OPTIONAL),
                           "subjects": sorted(story.SUBJECTS)})

    def read_story(slug: str) -> str:
        """The exact text of a filed story with its hash, its facts, the passages others wrote
        (`quoted`), the engine's own caveats, the titles of all counted votes (`titles`: a story
        fails if some are about something else), how many questions the writer asked first, and what
        reviewers already refuted about this manager (`refuted_before`)."""
        text = story._stored(slug)
        plan = story._load(story._dir(slug) / "plan.json")
        now = story.build(plan, handle.current())
        return json.dumps({"text": text, "text_sha256": story.sha(text), "facts": plan["facts"],
                           "quoted": now["quoted"], "caveats": now["caveats"], "titles": now["titles"],
                           "queries_before_filing": story._load(
                               story._dir(slug) / "data-as-of.json")["queries"],
                           "refuted_before": [r for i in now["institutions"]
                                              for r in story.rejected_before(i)],
                           "problems": now["problems"]}, ensure_ascii=False)

    def file_review(slug: str, text_sha256: str, verdict: str, attempts: list[str]) -> str:
        """Record your verdict (`stands` or `fails`) on the text you read (its `text_sha256`),
        with at least three attempts to refute it: what you checked and what came out."""
        return json.dumps(story.file_review(slug, text_sha256, verdict, attempts))

    for fn in {"writer": (story_format, file_story), "reviewer": (read_story, file_review)}[role]:
        mcp.tool()(fn)
    return mcp


def main() -> None:
    role = sys.argv[1] if len(sys.argv) > 1 else "writer"
    if role not in ("writer", "reviewer"):
        raise SystemExit("usage: python -m glasshouse.engine_mcp writer|reviewer")
    handle = EngineHandle()
    handle.current()                                # fail at once if there is no engine
    make_server(role, handle).run()


if __name__ == "__main__":
    main()
