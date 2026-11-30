"""MCP server for the evidence engine — the operator's local investigator.

Unlike `mcp_server.py` (which serves only the PUBLISHED snapshot to the world),
this exposes the working engine index to an agent running on the operator's own
machine. It is read-only by construction: the engine opens both databases with
mode=ro, and the one writing tool, `file_draft`, writes only under data/desk/.

    python -m glasshouse.engine_mcp

Nothing here publishes or sends. A filed draft is an unverified lead until
`verify_draft` passes AND a person reviews it.
"""

from __future__ import annotations

import inspect
import json
import os
import re

from . import desk, engine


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


def main() -> None:
    import functools

    from mcp.server.fastmcp import FastMCP

    mcp = FastMCP("glasshouse-engine")
    handle = EngineHandle()
    handle.current()  # fail fast if not built

    def bind(name: str):
        method = getattr(engine.Engine, name)

        @functools.wraps(method)
        def tool(*args, **kwargs):
            return getattr(handle.current(), name)(*args, **kwargs)
        return tool

    for name in engine.TOOLS:
        fn = bind(name)
        # drop `self` from the advertised signature
        sig = inspect.signature(fn)
        fn.__signature__ = sig.replace(parameters=list(sig.parameters.values())[1:])
        mcp.tool(name=name)(fn)

    @mcp.tool()
    def file_draft(draft_json: str) -> str:
        """File a draft (the JSON format in desk.py) and get its verification
        report back. Re-file under the same slug to fix what failed."""
        draft = json.loads(draft_json)
        slug = re.sub(r"[^a-z0-9-]+", "-", str(draft.get("slug", "")).lower()).strip("-")
        if not slug:
            return json.dumps({"error": "draft needs a slug"})
        draft["slug"] = slug
        desk.DESK_DIR.mkdir(parents=True, exist_ok=True)
        path = desk.DESK_DIR / f"{slug}.json"
        path.write_text(json.dumps(draft, indent=1, ensure_ascii=False))
        return json.dumps(desk.verify_file(path), ensure_ascii=False)

    mcp.run()


if __name__ == "__main__":
    main()
