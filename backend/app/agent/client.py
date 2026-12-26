"""Only this adapter receives the caller's bearer token."""
import asyncio
from contextlib import asynccontextmanager

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from .provider import Failure


@asynccontextmanager
async def connect(url, token, emit):
    target = httpx.URL(url)
    if target.scheme != "https" and target.host not in {"127.0.0.1", "localhost", "::1"}:
        raise Failure("MCP_CONFIG", "Remote MCP requires HTTPS.")
    async with httpx.AsyncClient(
        headers={"Authorization": "Bearer " + token}, timeout=12,
        trust_env=False, follow_redirects=False,
    ) as http:
        async with streamable_http_client(url, http_client=http) as (read, write, _):
            async with ClientSession(read, write) as session:
                async with asyncio.timeout(15):
                    await session.initialize()
                    tools = (await session.list_tools()).tools
                yield Tools(session, {tool.name: tool for tool in tools}, emit)


class Tools:
    def __init__(self, session, tools, emit):
        self.session = session
        self.tools = tools
        self.emit = emit
        self.count = 0

    def schema(self, name):
        tool = self.tools[name]
        return {"type": "function", "function": {
            "name": name, "description": tool.description, "parameters": tool.inputSchema,
        }}

    async def call(self, name, **arguments):
        if self.count >= 8 or name not in self.tools:
            raise Failure("TOOL_LIMIT", "I couldn't complete this turn safely. Check your cart.")
        self.count += 1
        self.emit("tool_start", name=name)
        async with asyncio.timeout(15):
            result = await self.session.call_tool(name, arguments)
        data = result.structuredContent or {}
        self.emit("tool_end", name=name, ok=not result.isError)
        if result.isError:
            raise Failure(data.get("code", "TOOL_ERROR"), data.get("message", "Tool rejected the request"),
                          data.get("details"))
        return data
