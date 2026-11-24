import asyncio
import json
import logging
import sys
from pathlib import Path
from typing import Any

from django.conf import settings
from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport
from fastmcp.exceptions import ToolError
from pydantic import BaseModel

logger = logging.getLogger(__name__)


def _ensure_repo_root_on_path() -> None:
    """Dodaje katalog główny repozytorium do sys.path na potrzeby trybu in-process.

    Add the repository root directory to sys.path for in-process MCP mode.
    """
    repo_root = Path(settings.BASE_DIR).parent
    if str(repo_root) not in sys.path:
        sys.path.insert(0, str(repo_root))


def _serialize_tool_result(result: Any) -> dict[str, Any]:
    """Konwertuje wynik wywołania FastMCP (Pydantic/JSON/Text) na słownik Pythona.

    Serialize a FastMCP tool result (Pydantic/JSON/Text) into a Python dict.
    """
    data = getattr(result, "data", None)
    if isinstance(data, BaseModel):
        return data.model_dump()
    if isinstance(data, dict):
        return data
    content = getattr(result, "content", None) or []
    for item in content:
        text = getattr(item, "text", None)
        if text:
            try:
                parsed = json.loads(text)
                if isinstance(parsed, dict):
                    return parsed
                return {"result": parsed}
            except ValueError:
                return {"result": text}
    return {}


class MCPToolBridge:
    """Mostek łączący orkiestrator czatu Django z serwerem GIS FastMCP.

    Bridge connecting the Django chat orchestrator to the FastMCP GIS server.
    """

    def __init__(
        self,
        *,
        mode: str | None = None,
        server_url: str | None = None,
        internal_token: str | None = None,
    ) -> None:
        """Inicjalizuje mostek MCP z wybranym trybem transportu (auto/http/inprocess) i tokenem.

        Initialize the MCP bridge with transport mode (auto/http/inprocess) and token.
        """
        self.mode = (mode or getattr(settings, "MCP_MODE", "auto")).strip().lower()
        self.server_url = server_url or getattr(settings, "MCP_SERVER_URL", "")
        self.internal_token = (
            internal_token
            if internal_token is not None
            else getattr(settings, "MCP_INTERNAL_TOKEN", "")
        )

    def _build_http_transport(self, user_id: int | None = None) -> StreamableHttpTransport:
        """Buduje transport Streamable HTTP z nagłówkami X-MCP-Internal-Token i X-User-Id.

        Build a Streamable HTTP transport with X-MCP-Internal-Token and X-User-Id headers.
        """
        headers: dict[str, str] = {}
        if self.internal_token:
            headers["X-MCP-Internal-Token"] = self.internal_token
        if user_id is not None:
            headers["X-User-Id"] = str(user_id)
        return StreamableHttpTransport(self.server_url, headers=headers)

    async def _list_tools_http(self) -> list[Any]:
        """Pobiera listę narzędzi ze zdalnego serwera MCP przez HTTP.

        Fetch the available tools from the remote MCP HTTP server.
        """
        client = Client(self._build_http_transport())
        async with client:
            return await client.list_tools()

    async def _list_tools_inprocess(self) -> list[Any]:
        """Pobiera listę narzędzi z instancji FastMCP uruchomionej w tym samym procesie.

        Fetch the available tools from an in-process FastMCP server instance.
        """
        _ensure_repo_root_on_path()
        from mcp_server.server import mcp

        async with Client(mcp) as client:
            return await client.list_tools()

    async def _list_tools_async(self) -> list[dict[str, Any]]:
        """Asynchronicznie pobiera definicje narzędzi MCP (z fallbackiem HTTP -> in-process).

        Asynchronously fetch MCP tool schemas with HTTP to in-process fallback.
        """
        if self.mode == "http":
            tools = await self._list_tools_http()
        elif self.mode == "inprocess":
            tools = await self._list_tools_inprocess()
        else:
            try:
                tools = await self._list_tools_http()
            except Exception as exc:
                logger.warning(
                    "Serwer MCP HTTP (%s) niedostępny (%s), używam trybu in-process.",
                    self.server_url,
                    exc,
                )
                tools = await self._list_tools_inprocess()

        return [
            {
                "type": "function",
                "function": {
                    "name": tool.name,
                    "description": tool.description or "",
                    "parameters": tool.input_schema,
                },
            }
            for tool in tools
        ]

    async def _call_tool_http(
        self,
        *,
        user_id: int,
        name: str,
        arguments: dict[str, Any],
    ) -> dict[str, Any]:
        """Wywołuje narzędzie MCP przez HTTP w zaufanym kontekście użytkownika.

        Invoke an MCP tool over HTTP using a trusted user context.
        """
        client = Client(self._build_http_transport(user_id=user_id))
        async with client:
            result = await client.call_tool(name, arguments)
            return _serialize_tool_result(result)

    async def _call_tool_inprocess(
        self,
        *,
        user_id: int,
        name: str,
        arguments: dict[str, Any],
    ) -> dict[str, Any]:
        """Wywołuje narzędzie MCP w tym samym procesie z użyciem ContextVar user_id.

        Invoke an MCP tool in-process using the trusted user_id ContextVar.
        """
        _ensure_repo_root_on_path()
        from mcp_server.server import mcp, trusted_user_context

        async with Client(mcp) as client:
            with trusted_user_context(user_id):
                result = await client.call_tool(name, arguments)
                return _serialize_tool_result(result)

    async def _call_tool_async(
        self,
        *,
        user_id: int,
        name: str,
        arguments: dict[str, Any],
    ) -> dict[str, Any]:
        """Kieruje wywołanie narzędzia MCP do transportu HTTP lub lokalnego fallbacku.

        Route an MCP tool call to HTTP transport or the in-process fallback.
        """
        if self.mode == "http":
            return await self._call_tool_http(user_id=user_id, name=name, arguments=arguments)
        if self.mode == "inprocess":
            return await self._call_tool_inprocess(user_id=user_id, name=name, arguments=arguments)
        try:
            return await self._call_tool_http(user_id=user_id, name=name, arguments=arguments)
        except ToolError:
            raise
        except Exception as exc:
            logger.warning(
                "Serwer MCP HTTP (%s) niedostępny (%s), używam trybu in-process.",
                self.server_url,
                exc,
            )
            return await self._call_tool_inprocess(user_id=user_id, name=name, arguments=arguments)

    def list_tools(self) -> list[dict[str, Any]]:
        """Zwraca definicje narzędzi MCP sformatowane pod wywoływanie narzędzi w Ollama.

        Return MCP tool definitions formatted for Ollama tool calling.
        """
        return asyncio.run(self._list_tools_async())

    def call_tool(self, *, user_id: int, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """Wywołuje narzędzie MCP w zaufanym kontekście użytkownika i zwraca ustrukturyzowany JSON.

        Invoke an MCP tool with trusted user context and return structured JSON.
        """
        try:
            return asyncio.run(
                self._call_tool_async(user_id=user_id, name=name, arguments=arguments)
            )
        except ToolError as exc:
            raise RuntimeError(str(exc)) from exc
