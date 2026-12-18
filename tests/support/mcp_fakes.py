"""MCP stand-ins shared by tests that exercise MCP-backed tools and rendering.

Three tool test modules (charmlint, librarian ``/search-charms``, and the
inference-snap listing) each used to define their own near-identical
client/registry pair, and ``test_mcp_apps.py`` defined the SDK content-block
shapes inline.  They live here so a change to the MCP client surface is
mirrored in one place.

* :class:`FakeMCPClient` stands in for :class:`cantrip.mcp.client.MCPClient`
  as consumed by tools: a ``tools`` list and an awaitable ``call_tool``.
  Every call is recorded in :attr:`FakeMCPClient.calls`.
* :class:`FakeMCPRegistry` stands in for :class:`cantrip.mcp.MCPRegistry`'s
  ``get_client`` lookup.
* :class:`FakeTextBlock`, :class:`FakeUIBlock` and
  :class:`FakeMetaResourceBlock` mimic the MCP SDK content blocks that
  :func:`cantrip.mcp.client._content_to_structured` consumes, so tests can
  drive it without a live server.
"""

from __future__ import annotations

import dataclasses
import types
from typing import Any


class FakeMCPClient:
    """In-memory MCP client exposing only ``tools`` and ``call_tool``.

    Responses and injected errors are looked up by tool name by default.
    When ``key_argument`` is set, they are looked up by the value of that
    call argument instead (for example ``key_argument="name"`` lets one
    ``info`` tool return a different payload per snap).  A missing key
    yields an empty-text result.
    """

    def __init__(
        self,
        *,
        tools: list[str],
        responses: dict[str, str] | None = None,
        errors: dict[str, Exception] | None = None,
        key_argument: str | None = None,
    ) -> None:
        self.tools = [types.SimpleNamespace(name=name) for name in tools]
        self._responses = responses or {}
        self._errors = errors or {}
        self._key_argument = key_argument
        self.calls: list[tuple[str, dict[str, object]]] = []

    async def call_tool(self, name: str, arguments: dict[str, object]) -> object:
        """Record the call, then raise the injected error or return the canned text."""
        self.calls.append((name, arguments))
        key: object = name if self._key_argument is None else arguments.get(self._key_argument, "")
        if not isinstance(key, str):
            key = ""
        if key in self._errors:
            raise self._errors[key]
        return types.SimpleNamespace(text=self._responses.get(key, ""))


class FakeMCPRegistry:
    """Registry stand-in resolving server names to :class:`FakeMCPClient` instances."""

    def __init__(self, clients: dict[str, FakeMCPClient]) -> None:
        self._clients = clients

    def get_client(self, name: str) -> FakeMCPClient | None:
        """Return the client registered under ``name``, or ``None``."""
        return self._clients.get(name)


@dataclasses.dataclass
class FakeTextBlock:
    """MCP SDK ``TextContent`` shape."""

    text: str
    type: str = "text"


@dataclasses.dataclass
class FakeUIBlock:
    """MCP-Apps shape A: a dedicated ``ui`` content block carrying HTML."""

    html: str
    type: str = "ui"
    mimeType: str = "text/html"
    title: str | None = None
    meta: dict[str, Any] | None = None


@dataclasses.dataclass
class FakeMetaResourceBlock:
    """MCP-Apps shape B: a generic resource that carries a ``_meta`` field."""

    type: str = "resource"
    text: str = ""
    _meta: dict[str, Any] = dataclasses.field(default_factory=dict)
