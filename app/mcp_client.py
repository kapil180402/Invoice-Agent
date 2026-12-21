"""MCP client: starts the ERP MCP server as a subprocess (stdio) and lets the (synchronous) web
app call its tools. One long-lived session runs on a background thread."""
import asyncio
import json
import os
import sys
import threading

from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

from app import config


class ToolRefused(Exception):
    """The MCP server refused or failed the call (e.g. role not allowed)."""


class ERPClient:
    def __init__(self):
        self._loop = asyncio.new_event_loop()
        self._ready = threading.Event()
        self._error = None
        self._session = None
        threading.Thread(target=self._run, daemon=True, name="erp-mcp").start()
        if not self._ready.wait(timeout=60) or self._error:
            raise RuntimeError(f"Could not start the ERP MCP server: {self._error}")

    def _run(self):
        asyncio.set_event_loop(self._loop)
        self._loop.run_until_complete(self._main())

    async def _main(self):
        params = StdioServerParameters(command=sys.executable,
                                       args=["-m", "app.mcp_servers.erp_server"],
                                       env=dict(os.environ), cwd=str(config.BASE_DIR))
        try:
            async with stdio_client(params) as (read, write):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    self._session = session
                    self._ready.set()
                    await asyncio.Event().wait()      # keep the session open for the app's lifetime
        except Exception as e:  # pragma: no cover
            self._error = e
            self._ready.set()

    def call(self, tool: str, args: dict) -> dict:
        fut = asyncio.run_coroutine_threadsafe(self._session.call_tool(tool, args), self._loop)
        res = fut.result(timeout=60)
        text = res.content[0].text if res.content else ""
        if res.is_error:
            raise ToolRefused(text or "tool error")
        if res.structured_content is not None:
            return res.structured_content
        return json.loads(text)

    def list_tools(self) -> list[str]:
        fut = asyncio.run_coroutine_threadsafe(self._session.list_tools(), self._loop)
        return [t.name for t in fut.result(timeout=30).tools]


_client = None
_lock = threading.Lock()


def get_client() -> ERPClient:
    global _client
    with _lock:
        if _client is None:
            _client = ERPClient()
        return _client
