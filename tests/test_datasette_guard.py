"""The local datasette view of the ledger must refuse DNS-rebinding requests.

Same threat as the workbench (tests/test_review_fixes.py): a hostile page
re-points its own hostname at 127.0.0.1 and reads the whole ledger, including
operator-only tables. The guard is plain ASGI middleware so it is tested here
without datasette installed.
"""

import asyncio
import importlib.util
from pathlib import Path

PLUGIN = Path(__file__).resolve().parent.parent / "datasette" / "plugins" / "loopback_only.py"


def _guard():
    spec = importlib.util.spec_from_file_location("loopback_only", PLUGIN)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.LoopbackOnly


def _call(host: bytes | None, scope_type: str = "http"):
    reached, sent = [], []

    async def app(scope, receive, send):
        reached.append(scope["path"])

    async def send(msg):
        sent.append(msg)

    headers = [(b"host", host)] if host is not None else []
    scope = {"type": scope_type, "path": "/glasshouse/findings", "headers": headers}
    asyncio.run(_guard()(app)(scope, None, send))
    status = next((m["status"] for m in sent if m["type"] == "http.response.start"), None)
    return bool(reached), status


def test_loopback_hosts_reach_the_app():
    for host in (b"127.0.0.1:8001", b"localhost:8001", b"127.0.0.1", b"localhost"):
        assert _call(host) == (True, None), host


def test_rebound_or_missing_host_is_refused():
    for host in (b"evil.example:8001", b"127.0.0.1.evil.example", b"localhost.evil", None):
        assert _call(host) == (False, 403), host


def test_non_http_scopes_pass_through():
    assert _call(None, "lifespan")[0] is True
