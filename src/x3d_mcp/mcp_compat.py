"""One import point for the MCP Python SDK, so x3d-mcp runs on both 1.x and 2.x.

mcp 2.0 (28 Jul 2026) renamed ``mcp.server.fastmcp.FastMCP`` to ``mcp.server.mcpserver.MCPServer``
and moved the HTTP options (host, port, path, transport security) from the constructor to ``run()``.
Everything in src/ imports ``FastMCP``, ``Context`` and ``Image`` from here instead of from the SDK:

* on 1.x these are the SDK's own classes, unchanged;
* on 2.x ``FastMCP`` is a thin subclass of ``MCPServer`` that still takes ``host``, ``port`` and
  ``transport_security`` in the constructor, exposes them as ``settings.host`` and so on (as 1.x
  did), and passes them to ``run(transport="streamable-http")``.

``tool_content(result)`` turns what ``server.call_tool`` returns into the list of content blocks on
either major version (1.x returns a list or a ``(content, structured)`` tuple, 2.x a CallToolResult).
"""

from __future__ import annotations

from typing import Any

try:  # mcp >= 2
    from mcp.server.mcpserver import Context, Image
    from mcp.server.mcpserver.exceptions import ToolError  # noqa: F401
    from mcp.server.mcpserver import MCPServer as _Server

    MCP_MAJOR = 2
except ImportError:  # mcp 1.x
    from mcp.server.fastmcp import Context, FastMCP, Image  # noqa: F401
    from mcp.server.fastmcp.exceptions import ToolError  # noqa: F401

    MCP_MAJOR = 1

LOOPBACK = ("127.0.0.1", "localhost", "::1")

if MCP_MAJOR == 2:

    class _Settings:
        """The 2.x Settings model, plus the HTTP fields 1.x kept on ``settings``."""

        def __init__(self, base: Any, http: dict[str, Any]):
            object.__setattr__(self, "_base", base)
            object.__setattr__(self, "_http", http)

        def __getattr__(self, name: str) -> Any:
            http = object.__getattribute__(self, "_http")
            if name in http:
                return http[name]
            return getattr(object.__getattribute__(self, "_base"), name)

        def __setattr__(self, name: str, value: Any) -> None:
            http = object.__getattribute__(self, "_http")
            if name in http:
                http[name] = value
            else:
                setattr(object.__getattribute__(self, "_base"), name, value)

    class FastMCP(_Server):  # type: ignore[no-redef]
        """``MCPServer`` with the 1.x constructor's HTTP options."""

        def __init__(self, name: str | None = None, instructions: str | None = None, *,
                     host: str = "127.0.0.1", port: int = 8000, streamable_http_path: str = "/mcp",
                     transport_security: Any = None, **kwargs: Any):
            super().__init__(name, instructions=instructions, **kwargs)
            if transport_security is None and host in LOOPBACK:
                # 1.x turned on the DNS-rebinding checks for a loopback bind in the constructor,
                # and the blob routes read them from settings; 2.x does the same only when it
                # builds the app, so the routes would see None.
                from mcp.server.transport_security import TransportSecuritySettings
                transport_security = TransportSecuritySettings(
                    enable_dns_rebinding_protection=True,
                    allowed_hosts=["127.0.0.1:*", "localhost:*", "[::1]:*"],
                    allowed_origins=["http://127.0.0.1:*", "http://localhost:*", "http://[::1]:*"],
                )
            self.settings = _Settings(self.settings, {
                "host": host, "port": port, "streamable_http_path": streamable_http_path,
                "transport_security": transport_security,
            })

        def _http_kwargs(self) -> dict[str, Any]:
            s = self.settings
            return {"host": s.host, "port": s.port, "streamable_http_path": s.streamable_http_path,
                    "transport_security": s.transport_security}

        def run(self, transport: str = "stdio", **kwargs: Any) -> None:
            if transport == "streamable-http":
                kwargs = {**self._http_kwargs(), **kwargs}
            super().run(transport, **kwargs)  # type: ignore[arg-type]

        def streamable_http_app(self, **kwargs: Any):
            http = self._http_kwargs()
            http.pop("port")
            return super().streamable_http_app(**{**http, **kwargs})


def tool_content(result: Any) -> list:
    """The content blocks of a ``call_tool`` result, on mcp 1.x or 2.x."""
    if isinstance(result, tuple):          # 1.x with structured output: (content, structured)
        result = result[0]
    content = getattr(result, "content", None)
    if content is not None and not isinstance(result, list):   # 2.x CallToolResult
        return list(content)
    return list(result)                    # 1.x: a sequence of content blocks


async def call_tool(server: Any, name: str, arguments: dict[str, Any]) -> list:
    """``server.call_tool(name, arguments)`` as a list of content blocks, on mcp 1.x or 2.x."""
    return tool_content(await server.call_tool(name, arguments))


def http_session(url: str, headers: dict[str, str] | None = None):
    """An initialised ``ClientSession`` on a streamable-HTTP server, on mcp 1.x or 2.x.

    1.x yields ``(read, write, get_session_id)`` from ``streamablehttp_client(url, headers=...)``;
    2.x yields ``(read, write)`` from ``streamable_http_client(url, http_client=...)`` and takes its
    headers on an ``httpx2.AsyncClient``. Use as ``async with http_session(url, headers) as s:``.
    """
    from contextlib import asynccontextmanager

    from mcp import ClientSession

    @asynccontextmanager
    async def _open():
        if MCP_MAJOR == 2:
            import httpx2
            from mcp.client.streamable_http import streamable_http_client
            async with httpx2.AsyncClient(headers=headers or {}) as client:
                async with streamable_http_client(url, http_client=client) as streams:
                    async with ClientSession(streams[0], streams[1]) as session:
                        await session.initialize()
                        yield session
        else:
            from mcp.client.streamable_http import streamablehttp_client
            async with streamablehttp_client(url, headers=headers) as streams:
                async with ClientSession(streams[0], streams[1]) as session:
                    await session.initialize()
                    yield session

    return _open()


def _field(obj: Any, camel: str, snake: str) -> Any:
    """A protocol-type field: 1.x names it in camelCase (inputSchema), 2.x in snake_case."""
    return getattr(obj, snake) if hasattr(obj, snake) else getattr(obj, camel)


def input_schema(tool: Any) -> dict:
    return _field(tool, "inputSchema", "input_schema")


def output_schema(tool: Any) -> dict | None:
    return _field(tool, "outputSchema", "output_schema")


def uri_template(template: Any) -> str:
    return _field(template, "uriTemplate", "uri_template")


class SessionStore:
    """State kept per client session: a value from ``factory()`` for each connected session.

    mcp 1.x hands every request of a session the same ServerSession object, so the object is the key. mcp 2.x
    builds a new one per HTTP request, so there the ``mcp-session-id`` header is the key (kept in a bounded
    least-recently-used table so abandoned sessions cannot pile up). ``get`` returns None when the call has no
    live session (a direct in-process call), and the caller then uses its module-level fallback.
    """

    def __init__(self, factory, keep: int = 256):
        import weakref
        from collections import OrderedDict
        self._factory = factory
        self._keep = keep
        self._by_object = weakref.WeakKeyDictionary()
        self._by_id = OrderedDict()

    def get(self, ctx):
        try:
            session = ctx.session
        except (ValueError, AttributeError):
            return None
        if session is None:
            return None
        sid = None
        try:
            headers = ctx.headers
            sid = headers.get("mcp-session-id") if headers else None
        except Exception:
            sid = None
        if isinstance(sid, str) and sid:
            value = self._by_id.get(sid)
            if value is None:
                value = self._by_id[sid] = self._factory()
                while len(self._by_id) > self._keep:
                    self._by_id.popitem(last=False)
            else:
                self._by_id.move_to_end(sid)
            return value
        value = self._by_object.get(session)
        if value is None:
            value = self._by_object[session] = self._factory()
        return value
