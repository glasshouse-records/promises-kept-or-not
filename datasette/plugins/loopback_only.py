"""Datasette plugin: serve the local ledger only to requests addressed to loopback.

DNS-rebinding guard. A hostile web page can re-point its own hostname at
127.0.0.1; the browser then sends Host: evil.example to this server and the
page can read every table, operator-only ones included. Binding to 127.0.0.1
does not stop that; checking the Host header does.

Loaded with `datasette ... --plugins-dir datasette/plugins` (.claude/launch.json).
"""

LOOPBACK = {"127.0.0.1", "localhost"}


def _hostname(headers) -> str:
    for k, v in headers:
        if k == b"host":
            host = v.decode("latin-1")
            return host.rsplit(":", 1)[0] if host.count(":") == 1 else host
    return ""


class LoopbackOnly:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket") and _hostname(scope.get("headers", [])) not in LOOPBACK:
            if scope["type"] == "http":
                await send({"type": "http.response.start", "status": 403,
                            "headers": [(b"content-type", b"text/plain")]})
                await send({"type": "http.response.body", "body": b"forbidden host"})
            return
        await self.app(scope, receive, send)


try:
    from datasette import hookimpl

    @hookimpl
    def asgi_wrapper(datasette):
        return LoopbackOnly
except ImportError:  # tests import the middleware without datasette installed
    pass
