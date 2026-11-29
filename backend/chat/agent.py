"""Orkiestrator agenta GIS oparty na frameworku Pydantic AI oraz dostawcy Ollama.

GIS agent orchestrator powered by Pydantic AI and the Ollama provider.
"""

from __future__ import annotations

import json
import os
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

import httpx
from django.conf import settings
from openai import APIConnectionError, APIStatusError, APITimeoutError, AsyncOpenAI
from pydantic_ai import Agent, RunContext, ToolDefinition
from pydantic_ai.exceptions import ModelHTTPError, UsageLimitExceeded
from pydantic_ai.messages import ModelMessage, ModelRequest, ModelResponse, TextPart, UserPromptPart
from pydantic_ai.models import Model
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.providers.ollama import OllamaProvider
from pydantic_ai.settings import ModelSettings
from pydantic_ai.usage import UsageLimits

from chat.llm.base import LLMServiceError
from chat.mcp_bridge import MCPToolBridge
from chat.models import ChatMessage, Conversation
from gis.models import UserArea


@dataclass
class GisAgentDeps:
    """Zależności kontekstowe przekazywane do agenta Pydantic AI w trakcie tury czatu.

    Runtime dependencies injected into the Pydantic AI agent for a single chat turn.
    """

    user: Any
    conversation: Conversation
    bridge: MCPToolBridge
    allow_tools: bool = True
    prior_selection_id: int | None = None
    inferred_sort: str | None = None
    force_plain_text: bool = False
    executed_tools: list[dict[str, Any]] = field(default_factory=list)
    seen_tool_signatures: set[tuple[str, str]] = field(default_factory=set)
    latest_selection_id: int | None = None


def _ollama_openai_base_url(base_url: str) -> str:
    """Normalizuje bazowy adres Ollama do ścieżki kompatybilnej z OpenAI (/v1).

    Normalize an Ollama base URL to its OpenAI-compatible /v1 endpoint prefix.
    """
    cleaned = base_url.rstrip("/")
    return cleaned if cleaned.endswith("/v1") else f"{cleaned}/v1"


def build_default_pydantic_model() -> Model:
    """Tworzy model OpenAIChatModel z dostawcą OllamaProvider na podstawie ustawień Django.

    Build an OpenAIChatModel backed by OllamaProvider from Django settings.
    """
    base_url = getattr(settings, "OLLAMA_BASE_URL", "http://localhost:11434")
    model_name = getattr(settings, "OLLAMA_MODEL", "qwen3:1.7b")
    timeout = float(getattr(settings, "OLLAMA_TIMEOUT", 180.0))
    num_ctx = int(getattr(settings, "OLLAMA_NUM_CTX", 8192))

    async_client = AsyncOpenAI(
        base_url=_ollama_openai_base_url(base_url),
        api_key=os.getenv("OLLAMA_API_KEY") or "ollama",
        timeout=timeout,
    )
    provider = OllamaProvider(openai_client=async_client)
    return OpenAIChatModel(
        model_name,
        provider=provider,
        settings=ModelSettings(
            temperature=0.0,
            extra_body={"options": {"num_ctx": num_ctx}},
        ),
    )


def build_pydantic_message_history(history: Sequence[dict[str, Any]]) -> list[ModelMessage]:
    """Konwertuje oczyszczoną historię rozmowy z bazy na obiekty ModelMessage Pydantic AI.

    Convert cleaned chat history dicts into Pydantic AI ModelRequest/ModelResponse objects.
    """
    messages: list[ModelMessage] = []
    for item in history:
        role = item.get("role")
        content = str(item.get("content") or "")
        if not content:
            continue
        if role == ChatMessage.Role.USER:
            messages.append(ModelRequest(parts=[UserPromptPart(content=content)]))
        elif role == ChatMessage.Role.ASSISTANT:
            messages.append(ModelResponse(parts=[TextPart(content=content)]))
    return messages


def _prepare_gis_tool(
    ctx: RunContext[GisAgentDeps],
    tool_def: ToolDefinition,
) -> ToolDefinition | None:
    """Dynamicznie kontroluje dostępność narzędzi w bieżącym kroku agenta Pydantic AI.

    Dynamically gate available GIS tools during each Pydantic AI agent step.
    """
    if not ctx.deps.allow_tools or ctx.deps.force_plain_text or ctx.deps.conversation.area is None:
        return None
    if tool_def.name == "summarize_selection" and ctx.deps.prior_selection_id is None:
        return None
    if ctx.deps.inferred_sort is not None and tool_def.name != "search_features":
        return None
    return tool_def


def _run_mcp_tool(
    ctx: RunContext[GisAgentDeps],
    tool_name: str,
    raw_args: dict[str, Any],
) -> dict[str, Any]:
    """Normalizuje argumenty, wykonuje audytowane wywołanie MCP i przygotowuje wynik dla LLM.

    Normalize tool arguments, execute audited MCP call, and return compact LLM payload.
    """
    from chat.services import (
        _execute_tool_with_audit,
        _prepare_tool_payload_for_llm,
        _sanitize_tool_arguments,
    )

    area: UserArea | None = ctx.deps.conversation.area
    default_area_id = area.id if area is not None else None
    tool_args = _sanitize_tool_arguments(
        tool_name,
        raw_args,
        default_area_id=default_area_id,
    )
    if tool_name == "search_features" and ctx.deps.inferred_sort is not None:
        tool_args.setdefault("sort_by", ctx.deps.inferred_sort)
        tool_args["limit"] = 1

    signature = (tool_name, json.dumps(tool_args, sort_keys=True, ensure_ascii=False))
    if signature in ctx.deps.seen_tool_signatures:
        ctx.deps.force_plain_text = True
        return {
            "notice": (
                "To narzędzie z tymi argumentami było już wywołane w tej turze. "
                "Odpowiedz teraz użytkownikowi na podstawie wcześniej pobranych danych."
            )
        }

    ctx.deps.seen_tool_signatures.add(signature)
    tool_result = _execute_tool_with_audit(
        user=ctx.deps.user,
        conversation=ctx.deps.conversation,
        bridge=ctx.deps.bridge,
        name=tool_name,
        arguments=tool_args,
    )
    if isinstance(tool_result.get("selection_id"), int):
        ctx.deps.latest_selection_id = tool_result["selection_id"]

    ctx.deps.executed_tools.append(
        {"name": tool_name, "arguments": tool_args, "result": tool_result}
    )
    if ctx.deps.inferred_sort is not None:
        ctx.deps.force_plain_text = True
    return _prepare_tool_payload_for_llm(tool_name, tool_result)


gis_agent: Agent[GisAgentDeps, str] = Agent(
    defer_model_check=True,
    deps_type=GisAgentDeps,
    output_type=str,
    retries=1,
)


@gis_agent.tool(prepare=_prepare_gis_tool)
def select_by_polygon(
    ctx: RunContext[GisAgentDeps],
    area_id: int | None = None,
    layer_name: str = "buildings",
    building_type: str | None = None,
    name_query: str | None = None,
    **extra_args: Any,
) -> dict[str, Any]:
    """Zlicza i grupuje obiekty ('buildings' lub 'places') w wybranym obszarze
    oraz zapisuje selekcję do statystyk kategorii.
    """
    raw_args = {
        "area_id": area_id,
        "layer_name": layer_name,
        "building_type": building_type,
        "name_query": name_query,
        **extra_args,
    }
    return _run_mcp_tool(ctx, "select_by_polygon", raw_args)


@gis_agent.tool(prepare=_prepare_gis_tool)
def search_features(
    ctx: RunContext[GisAgentDeps],
    area_id: int | None = None,
    layer_name: str = "buildings",
    building_type: str | None = None,
    name_query: str | None = None,
    sort_by: str | None = None,
    limit: int = 10,
    **extra_args: Any,
) -> dict[str, Any]:
    """Wyszukuje konkretne budynki lub miejsca BDOT10k ('buildings' lub 'places')
    według nazwy, typu lub funkcji z kondygnacjami i adresami PRG.
    Ustaw sort_by='levels_desc' dla najwyższych budynków lub 'levels_asc' dla najniższych.
    """
    raw_args = {
        "area_id": area_id,
        "layer_name": layer_name,
        "building_type": building_type,
        "name_query": name_query,
        "sort_by": sort_by,
        "limit": limit,
        **extra_args,
    }
    return _run_mcp_tool(ctx, "search_features", raw_args)


@gis_agent.tool(prepare=_prepare_gis_tool)
def count_features(
    ctx: RunContext[GisAgentDeps],
    area_id: int | None = None,
    selection_id: int | None = None,
    building_type: str | None = None,
    **extra_args: Any,
) -> dict[str, Any]:
    """Zlicza budynki w wybranym obszarze użytkownika lub w zapisanej wcześniej selekcji."""
    raw_args = {
        "area_id": area_id,
        "selection_id": selection_id,
        "building_type": building_type,
        **extra_args,
    }
    return _run_mcp_tool(ctx, "count_features", raw_args)


@gis_agent.tool(prepare=_prepare_gis_tool)
def summarize_selection(
    ctx: RunContext[GisAgentDeps],
    selection_id: int | None = None,
    **extra_args: Any,
) -> dict[str, Any]:
    """Zwraca łączną liczbę obiektów oraz rozkład kategorii dla zapisanej selekcji."""
    resolved_selection_id = (
        selection_id if selection_id is not None else ctx.deps.prior_selection_id
    )
    raw_args = {"selection_id": resolved_selection_id, **extra_args}
    return _run_mcp_tool(ctx, "summarize_selection", raw_args)


@gis_agent.tool(prepare=_prepare_gis_tool)
def calculate_area(
    ctx: RunContext[GisAgentDeps],
    area_id: int | None = None,
    **extra_args: Any,
) -> dict[str, Any]:
    """Oblicza powierzchnię zapisanego obszaru użytkownika w m² i hektarach w układzie EPSG:2180."""
    raw_args = {"area_id": area_id, **extra_args}
    return _run_mcp_tool(ctx, "calculate_area", raw_args)


def _map_agent_exception(exc: Exception) -> str:
    """Tłumaczy wyjątki Pydantic AI oraz błędy sieciowe Ollama na czytelny komunikat po polsku.

    Translate Pydantic AI exceptions and Ollama transport errors into user-facing Polish notices.
    """
    base_url = getattr(settings, "OLLAMA_BASE_URL", "http://localhost:11434")
    timeout = float(getattr(settings, "OLLAMA_TIMEOUT", 180.0))

    if isinstance(exc, LLMServiceError):
        return f"Asystent AI jest chwilowo niedostępny: {exc}"
    if isinstance(exc, UsageLimitExceeded):
        return (
            "Osiągnięto limit wywołań narzędzi GIS w jednej odpowiedzi. "
            "Doprecyzuj pytanie lub spróbuj ponownie."
        )
    if isinstance(exc, (APITimeoutError, httpx.TimeoutException)):
        return (
            "Asystent AI jest chwilowo niedostępny: "
            f"Przekroczono limit czasu ({timeout:.0f}s) odpowiedzi z Ollama."
        )
    if isinstance(exc, (ModelHTTPError, APIStatusError)):
        status_code = getattr(exc, "status_code", "HTTP")
        detail = str(exc)[:200]
        return (
            f"Asystent AI jest chwilowo niedostępny: Błąd serwera Ollama ({status_code}): {detail}"
        )
    if isinstance(exc, (APIConnectionError, httpx.HTTPError)):
        return (
            f"Asystent AI jest chwilowo niedostępny: Nie udało się połączyć z serwerem Ollama "
            f"({base_url}). Upewnij się, że działa."
        )
    return f"Wystąpił błąd podczas komunikacji z narzędziami GIS: {exc}"


def run_gis_agent_turn(
    *,
    user: Any,
    conversation: Conversation,
    message_text: str,
    history: Sequence[dict[str, Any]],
    prior_selection_id: int | None,
    bridge: MCPToolBridge,
    model: Model | None = None,
) -> tuple[str, list[dict[str, Any]], int | None]:
    """Uruchamia pojedynczą turę konwersacji przez agenta Pydantic AI.

    Run one chat turn via the Pydantic AI GIS agent and return reply, tools, and selection ID.
    """
    from chat.services import (
        _build_system_prompt,
        _infer_sort_by_from_question,
        _is_capability_question,
        _sanitize_assistant_reply,
        _should_enforce_gis_tool,
        _should_nudge_for_tool_call,
        _strip_thinking_blocks,
    )

    is_capability = _is_capability_question(message_text)
    area = conversation.area
    allow_tools = area is not None and not is_capability
    inferred_sort = _infer_sort_by_from_question(message_text)
    system_prompt = _build_system_prompt(
        area,
        prior_selection_id,
        capability_overview=is_capability,
    )
    max_rounds = int(getattr(settings, "MAX_TOOL_CALL_ROUNDS", 5))
    resolved_model = model or build_default_pydantic_model()
    deps = GisAgentDeps(
        user=user,
        conversation=conversation,
        bridge=bridge,
        allow_tools=allow_tools,
        prior_selection_id=prior_selection_id,
        inferred_sort=inferred_sort,
    )
    message_history = build_pydantic_message_history(history)
    usage_limits = UsageLimits(tool_calls_limit=max_rounds)

    reply_text = ""
    try:
        result = gis_agent.run_sync(
            message_text,
            model=resolved_model,
            deps=deps,
            instructions=system_prompt,
            message_history=message_history,
            usage_limits=usage_limits,
        )
        candidate_reply = _strip_thinking_blocks(result.output or "")

        needs_tool_check = (
            allow_tools
            and area is not None
            and not deps.executed_tools
            and _should_enforce_gis_tool(message_text, candidate_reply)
        )
        if needs_tool_check:
            nudge_prompt = (
                "Nie odpowiadaj z pamięci ani 'Nieznany' przed sprawdzeniem bazy GIS. "
                "Wywołaj teraz odpowiednie narzędzie (np. search_features lub "
                f"select_by_polygon dla area_id={area.id}) i opisz wynik."
            )
            result = gis_agent.run_sync(
                nudge_prompt,
                model=resolved_model,
                deps=deps,
                instructions=system_prompt,
                message_history=result.all_messages(),
                usage_limits=usage_limits,
            )
            candidate_reply = _strip_thinking_blocks(result.output or "")

        if (
            not candidate_reply or _should_nudge_for_tool_call(candidate_reply)
        ) and deps.executed_tools:
            deps.force_plain_text = True
            summary_result = gis_agent.run_sync(
                "Na podstawie powyższych danych z narzędzia GIS napisz teraz krótką i czytelną "
                "odpowiedź po polsku dla użytkownika.",
                model=resolved_model,
                deps=deps,
                instructions=system_prompt,
                message_history=result.all_messages(),
                usage_limits=usage_limits,
            )
            candidate_reply = _strip_thinking_blocks(summary_result.output or "")

        reply_text = candidate_reply
    except Exception as exc:
        reply_text = _map_agent_exception(exc)

    if not reply_text:
        reply_text = "Nie udało się wygenerować odpowiedzi tekstowej na podstawie wyników."
    elif not reply_text.startswith(
        (
            "Asystent AI jest chwilowo niedostępny:",
            "Wystąpił błąd podczas komunikacji z narzędziami GIS:",
            "Osiągnięto limit wywołań narzędzi GIS w jednej odpowiedzi.",
        )
    ):
        reply_text = _sanitize_assistant_reply(reply_text, area)

    return reply_text, deps.executed_tools, deps.latest_selection_id
