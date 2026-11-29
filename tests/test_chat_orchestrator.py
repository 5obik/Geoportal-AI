from unittest.mock import MagicMock, patch

import httpx
import pytest
from django.contrib.auth import get_user_model
from django.contrib.gis.geos import MultiPolygon, Polygon

from chat.llm.base import LLMServiceError
from chat.llm.ollama import OllamaClient
from chat.mcp_bridge import MCPToolBridge
from chat.models import ChatMessage, ToolExecutionLog
from chat.services import (
    _build_system_prompt,
    _parse_tool_arguments,
    _strip_thinking_blocks,
    record_chat_turn,
)
from gis.models import Building, UserArea
from gis.services import calculate_area_m2


def test_ollama_client_sends_tools_and_omits_think_by_default() -> None:
    """Sprawdza payload OllamaClient oraz obsługę opcjonalnej flagi think.

    Verify OllamaClient request payload and optional think-flag handling.
    """
    mock_resp = MagicMock()
    mock_resp.json.return_value = {"message": {"role": "assistant", "content": "Gotowe."}}
    mock_resp.raise_for_status.return_value = None

    mock_http = MagicMock()
    mock_http.__enter__.return_value = mock_http
    mock_http.post.return_value = mock_resp

    client = OllamaClient("http://localhost:11434/", "qwen2.5:3b", timeout=15.0)
    tools = [{"type": "function", "function": {"name": "calculate_area", "parameters": {}}}]

    with patch("chat.llm.ollama.httpx.Client", return_value=mock_http):
        data = client.chat_with_tools([{"role": "user", "content": "Hej"}], tools)

    assert data["message"]["content"] == "Gotowe."
    _, kwargs = mock_http.post.call_args
    assert kwargs["json"]["model"] == "qwen2.5:3b"
    assert "think" not in kwargs["json"]
    assert kwargs["json"]["options"] == {"temperature": 0.0, "num_ctx": 4096}
    assert kwargs["json"]["tools"] == tools

    client_with_think = OllamaClient("http://localhost:11434/", "qwen3:4b", think=False)
    with patch("chat.llm.ollama.httpx.Client", return_value=mock_http):
        client_with_think.chat_with_tools([{"role": "user", "content": "Hej"}], tools)
    _, kwargs2 = mock_http.post.call_args
    assert kwargs2["json"]["think"] is False


def test_ollama_client_raises_llm_service_error_on_timeout() -> None:
    """Sprawdza mapowanie wyjątku TimeoutException na błąd LLMServiceError.

    Verify that httpx TimeoutException is mapped to LLMServiceError.
    """
    mock_http = MagicMock()
    mock_http.__enter__.return_value = mock_http
    mock_http.post.side_effect = httpx.TimeoutException("timed out")

    client = OllamaClient("http://localhost:11434", "qwen3:4b", timeout=5.0)
    with (
        patch("chat.llm.ollama.httpx.Client", return_value=mock_http),
        pytest.raises(LLMServiceError, match="limit czasu"),
    ):
        client.chat_with_tools([{"role": "user", "content": "Hej"}], [])


def test_parse_tool_arguments_handles_dict_and_json_string() -> None:
    """Sprawdza parsowanie argumentów narzędzi ze słownika, ciągu JSON i błędnych danych.

    Verify parsing tool arguments from dicts, JSON strings, and invalid inputs.
    """
    assert _parse_tool_arguments({"area_id": 5}) == {"area_id": 5}
    assert _parse_tool_arguments('{"area_id": 5}') == {"area_id": 5}
    assert _parse_tool_arguments("invalid json") == {}


def test_strip_thinking_blocks() -> None:
    """Sprawdza usuwanie bloków <think>...</think> z odpowiedzi modelu LLM.

    Verify removal of <think>...</think> reasoning blocks from LLM replies.
    """
    assert _strip_thinking_blocks("<think>reasoning</think>\n\nOdpowiedź") == "Odpowiedź"
    assert _strip_thinking_blocks("internal thoughts\n</think>\n\n42 budynki") == "42 budynki"
    assert _strip_thinking_blocks('<tool_response>{"ok": true}</tool_response>') == ""
    assert _strip_thinking_blocks("Zwykła odpowiedź") == "Zwykła odpowiedź"


def test_build_system_prompt_without_area() -> None:
    """Sprawdza treść promptu systemowego, gdy użytkownik nie wybrał jeszcze obszaru.

    Verify system prompt instructions when no user area is currently selected.
    """
    prompt = _build_system_prompt(None)
    assert "Aktualnie wybrany obszar" not in prompt
    assert "narysowanie" in prompt


def test_mcp_bridge_auto_falls_back_to_inprocess_when_http_unreachable() -> None:
    """Sprawdza fallback mostka MCP do trybu in-process po błędzie połączenia HTTP.

    Verify MCPToolBridge auto fallback to in-process mode when HTTP is unreachable.
    """
    bridge = MCPToolBridge(mode="auto", server_url="http://127.0.0.1:59999/mcp")
    with patch.object(
        bridge,
        "_list_tools_http",
        side_effect=ConnectionRefusedError("unreachable"),
    ):
        tools = bridge.list_tools()
    assert len(tools) == 5
    assert {t["function"]["name"] for t in tools} >= {"select_by_polygon", "count_features"}


class FakeToolCallingLLM:
    """Deterministyczna atrapa LLM symulująca wywołanie narzędzia i końcową odpowiedź.

    Deterministic fake LLM simulating one tool call round followed by a final answer.
    """

    def __init__(self, area_id: int) -> None:
        """Zapisuje identyfikator area_id używany w symulowanym wywołaniu narzędzia.

        Store the area_id used in the simulated MCP tool call.
        """
        self.area_id = area_id
        self.calls = 0

    def chat_with_tools(self, messages, tools):
        """Zwraca najpierw wywołanie select_by_polygon, a następnie odpowiedź tekstową.

        Return a select_by_polygon tool call first, then a final text reply.
        """
        self.calls += 1
        if self.calls == 1:
            return {
                "message": {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "call_1",
                            "function": {
                                "name": "select_by_polygon",
                                "arguments": {"area_id": self.area_id},
                            },
                        }
                    ],
                }
            }
        return {
            "message": {
                "role": "assistant",
                "content": "Na wybranym obszarze znajdują się 2 budynki (1 school, 1 residential).",
            }
        }


@pytest.mark.integration
def test_chat_orchestrator_calls_mcp_logs_audit_and_links_selection(
    transactional_db, api_client
) -> None:
    """Testuje pełną turę orkiestracji czatu, audyt MCP oraz izolację konwersacji.

    Test end-to-end chat orchestration, MCP audit logging, and owner isolation.
    """
    user_model = get_user_model()
    user = user_model.objects.create_user(username="chat_user", password="password-123")
    other_user = user_model.objects.create_user(username="chat_other", password="password-123")

    area_poly = Polygon.from_bbox((21.00, 52.22, 21.02, 52.24))
    area_poly.srid = 4326
    area = UserArea.objects.create(
        owner=user,
        name="Centrum",
        geom=area_poly,
        area_m2=calculate_area_m2(area_poly),
    )

    Building.objects.create(
        lokalny_id="bdot-2001",
        idegib="146502_1_BUD",
        name="Budynek 1",
        building_type="budynek wielorodzinny",
        geom=MultiPolygon(Polygon.from_bbox((21.005, 52.225, 21.006, 52.226)), srid=4326),
    )
    Building.objects.create(
        lokalny_id="bdot-2002",
        idegib="146502_2_BUD",
        name="Szkoła 2",
        building_type="szkoła podstawowa",
        geom=MultiPolygon(Polygon.from_bbox((21.010, 52.230, 21.011, 52.231)), srid=4326),
    )

    fake_llm = FakeToolCallingLLM(area_id=area.id)
    conversation, user_msg, assistant_msg = record_chat_turn(
        user=user,
        message_text="Ile budynków jest na tym obszarze?",
        area_id=area.id,
        llm_client=fake_llm,
        mcp_bridge=MCPToolBridge(mode="inprocess"),
    )

    assert user_msg.role == ChatMessage.Role.USER
    assert assistant_msg.role == ChatMessage.Role.ASSISTANT
    assert "2 budynki" in assistant_msg.content
    assert assistant_msg.selection_id is not None

    log = ToolExecutionLog.objects.get(conversation=conversation)
    assert log.tool_name == "select_by_polygon"
    assert log.status == ToolExecutionLog.Status.SUCCESS
    assert log.arguments_json == {"area_id": area.id}

    api_client.force_authenticate(user=user)
    conv_resp = api_client.get(f"/api/chat/conversations/{conversation.id}/")
    assert conv_resp.status_code == 200
    assert len(conv_resp.data["messages"]) == 2

    api_client.force_authenticate(user=other_user)
    assert api_client.get(f"/api/chat/conversations/{conversation.id}/").status_code == 404


def test_should_nudge_for_tool_call_detects_prose_tool_leaks() -> None:
    """Sprawdza wykrywanie opisów narzędzi w tekście odpowiedzi zamiast użycia tool_calls.

    Verify detection of prose tool-call descriptions or refusals instead of tool_calls.
    """
    from chat.services import _should_nudge_for_tool_call

    assert _should_nudge_for_tool_call("Wywołuję narzędzie select_by_polygon (area_id=5).")
    assert _should_nudge_for_tool_call("Nie mogę podać liczby budynków bez wyboru selekcji.")
    assert not _should_nudge_for_tool_call(
        "Moje funkcjonalności to podsumowanie liczby i kategorii dla zapisanej selekcji."
    )


def test_record_chat_turn_nudges_when_llm_describes_tool_in_prose(monkeypatch) -> None:
    """Sprawdza ponaglenie modelu LLM do wywołania narzędzia po odpowiedzi opisowej.

    Verify chat orchestrator nudges the LLM to emit tool_calls after a prose leak.
    """
    from types import SimpleNamespace

    from chat.services import record_chat_turn as run_turn

    class ProseThenToolLLM:
        """Atrapa LLM zwracająca najpierw opis wywołania narzędzia, a potem tool_call.

        Fake LLM emitting a prose tool description first and a real tool_call after nudging.
        """

        def __init__(self) -> None:
            """Inicjalizuje licznik wywołań modelu testowego.

            Initialize the invocation counter for the fake LLM.
            """
            self.calls = 0

        def chat_with_tools(self, messages, tools):
            """Symuluje trzy tury odpowiedzi modelu wraz z korektą ponaglającą.

            Simulate three model turns demonstrating the prose-to-tool nudge flow.
            """
            self.calls += 1
            if self.calls == 1:
                return {
                    "message": {
                        "role": "assistant",
                        "content": "Wywołuję narzędzie count_features dla area_id=5.",
                    }
                }
            if self.calls == 2:
                return {
                    "message": {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [
                            {
                                "id": "call_nudge_1",
                                "function": {"name": "count_features", "arguments": {"area_id": 5}},
                            }
                        ],
                    }
                }
            return {
                "message": {
                    "role": "assistant",
                    "content": "W obszarze znajduje się 3 budynki.",
                }
            }

    created_messages: list[dict] = []
    fake_user_msg = SimpleNamespace(content="podaj liczbe budynkow")

    class FakeManager:
        """Lekka atrapa menedżera Django ORM dla wiadomości i logów audytu.

        Lightweight mock Django ORM manager for chat messages and audit logs.
        """

        def filter(self, **kwargs):
            """Zwraca samego siebie w łańcuchu zapytań testowych.

            Return self for chained QuerySet filtering.
            """
            return self

        def order_by(self, *args):
            """Zwraca samego siebie bez wykonywania sortowania w bazie.

            Return self without performing database ordering.
            """
            return self

        def __getitem__(self, item):
            """Zwraca pustą historię dla wycinka QuerySet.

            Return an empty history list for QuerySet slicing.
            """
            return []

        def first(self):
            """Zwraca brak wcześniejszej selekcji w wątku.

            Return None indicating no prior selection exists.
            """
            return None

        def create(self, **kwargs):
            """Rejestruje tworzony rekord wiadomości lub logu narzędzia.

            Record the created message or tool execution log payload.
            """
            created_messages.append(kwargs)
            if kwargs.get("role") == ChatMessage.Role.USER:
                return fake_user_msg
            return SimpleNamespace(**kwargs)

    fake_manager = FakeManager()
    area = SimpleNamespace(id=5, name="Obszar 1", area_m2=1643.54)
    fake_conv = SimpleNamespace(id=99, area=area, messages=fake_manager)

    fake_bridge = MagicMock(spec=MCPToolBridge)
    fake_bridge.list_tools.return_value = [
        {"type": "function", "function": {"name": "count_features", "parameters": {}}}
    ]
    fake_bridge.call_tool.return_value = {"count": 3}

    monkeypatch.setattr(
        "chat.services.get_or_create_active_conversation", lambda u, area_id=None: fake_conv
    )
    monkeypatch.setattr("chat.services.ChatMessage.objects", FakeManager())
    monkeypatch.setattr("chat.services.ToolExecutionLog.objects", FakeManager())

    _, _, assistant_msg = run_turn(
        user=SimpleNamespace(id=1),
        message_text="podaj liczbe budynkow",
        area_id=5,
        llm_client=ProseThenToolLLM(),
        mcp_bridge=fake_bridge,
    )

    fake_bridge.call_tool.assert_called_once_with(
        user_id=1, name="count_features", arguments={"area_id": 5}
    )
    assert "3 budynki" in assistant_msg.content


def test_compact_tool_result_for_llm_strips_empty_fields_and_caps_samples() -> None:
    """Sprawdza usuwanie pustych pól i limit próbek przekazywanych do modelu LLM.

    Verify stripping empty fields and capping sample lists in compacted tool output.
    """
    from chat.services import _compact_tool_result_for_llm

    raw = {
        "selection_id": 12,
        "total_count": 77,
        "categories": {"apartments": 22},
        "matched_samples": [
            {
                "id": i,
                "lokalny_id": f"bdot-{1000 + i}",
                "idegib": "",
                "name": "" if i % 2 else f"Budynek {i}",
                "building_type": "budynek wielorodzinny",
                "funkcja_ogolna": "budynki mieszkalne",
                "levels": None,
                "kategoria_istnienia": "",
            }
            for i in range(15)
        ],
    }
    compact = _compact_tool_result_for_llm(raw)
    assert compact["categories"] == {"apartments": 22}
    assert len(compact["matched_samples"]) == 10
    assert compact["samples_omitted"] == 5
    assert "levels" not in compact["matched_samples"][0]
    assert "idegib" not in compact["matched_samples"][0]
    assert "name" not in compact["matched_samples"][1]
    assert compact["matched_samples"][0]["name"] == "Budynek 0"


def test_build_history_messages_skips_assistant_error_turns() -> None:
    """Sprawdza pomijanie wcześniejszych błędów technicznych przy budowaniu historii czatu.

    Verify technical assistant error turns are omitted from rebuilt chat history.
    """
    from types import SimpleNamespace

    from chat.services import _build_history_messages

    fake_msgs = [
        SimpleNamespace(
            role=ChatMessage.Role.ASSISTANT,
            content="Asystent AI jest chwilowo niedostępny: Przekroczono limit czasu (120s)",
        ),
        SimpleNamespace(role=ChatMessage.Role.USER, content="retry 2"),
        SimpleNamespace(role=ChatMessage.Role.ASSISTANT, content="Oto 5 funkcji..."),
        SimpleNamespace(role=ChatMessage.Role.USER, content="jakie masz narzędzia"),
        SimpleNamespace(role=ChatMessage.Role.USER, content="retry 1"),
        SimpleNamespace(role=ChatMessage.Role.ASSISTANT, content="W obszarze jest 77 budynków."),
        SimpleNamespace(role=ChatMessage.Role.USER, content="ile budynków?"),
    ]

    class FakeQS(list):
        """Atrapa posortowanego QuerySet oparta na liście Pythona.

        List-backed fake QuerySet supporting order_by.
        """

        def order_by(self, *args):
            """Zwraca bieżącą listę bez dodatkowego sortowania.

            Return self without modifying list ordering.
            """
            return self

    class FakeManager:
        """Lekka atrapa menedżera wiadomości zwracająca obiekt FakeQS.

        Lightweight message manager mock returning FakeQS.
        """

        def filter(self, **kwargs):
            """Zwraca obiekt FakeQS z przygotowanymi wiadomościami testowymi.

            Return a FakeQS seeded with test messages.
            """
            return FakeQS(fake_msgs)

    history = _build_history_messages(SimpleNamespace(messages=FakeManager()))
    assert history == [
        {"role": ChatMessage.Role.USER, "content": "ile budynków?"},
        {"role": ChatMessage.Role.ASSISTANT, "content": "W obszarze jest 77 budynków."},
    ]


def test_capability_question_skips_gis_tool_calls(monkeypatch) -> None:
    """Sprawdza pominięcie wywołań narzędzi MCP dla pytań o możliwości asystenta.

    Verify GIS tools are omitted when the user asks about assistant capabilities.
    """
    from types import SimpleNamespace

    from chat.services import _is_capability_question
    from chat.services import record_chat_turn as run_turn

    assert _is_capability_question("jakie masz dostepne narzędzia")
    assert _is_capability_question("Co potrafisz zrobić?")
    assert not _is_capability_question("czy w tym obszarze są jakieś sklepy?")

    seen_tools: list[list] = []

    class CaptureToolsLLM:
        """Atrapa LLM rejestrująca przekazane definicje narzędzi.

        Fake LLM capturing the tool definitions passed in the request.
        """

        def chat_with_tools(self, messages, tools):
            """Zapisuje listę przekazanych narzędzi i zwraca odpowiedź opisową.

            Record passed tools and return a plain-text capability description.
            """
            seen_tools.append(tools)
            return {
                "message": {
                    "role": "assistant",
                    "content": "Mam dostępne 5 narzędzi GIS: select_by_polygon, search_features...",
                }
            }

    class FakeManager:
        """Lekka atrapa menedżera ORM używana w teście pytania o możliwości.

        Lightweight mock ORM manager for capability question testing.
        """

        def filter(self, **kwargs):
            """Zwraca samego siebie w łańcuchu zapytań testowych.

            Return self for chained QuerySet filtering.
            """
            return self

        def order_by(self, *args):
            """Zwraca samego siebie bez wykonywania sortowania w bazie.

            Return self without performing database ordering.
            """
            return self

        def __getitem__(self, item):
            """Zwraca pustą historię dla wycinka QuerySet.

            Return an empty history list for QuerySet slicing.
            """
            return []

        def first(self):
            """Zwraca brak wcześniejszej selekcji w wątku.

            Return None indicating no prior selection exists.
            """
            return None

        def create(self, **kwargs):
            """Zwraca atrapę utworzonego rekordu wiadomości lub logu.

            Return a SimpleNamespace stub for created messages or audit logs.
            """
            return SimpleNamespace(**kwargs)

    fake_mgr = FakeManager()
    area = SimpleNamespace(id=15, name="Obszar", area_m2=5000.0)
    fake_conv = SimpleNamespace(id=1, area=area, messages=fake_mgr)
    fake_bridge = MagicMock(spec=MCPToolBridge)

    monkeypatch.setattr(
        "chat.services.get_or_create_active_conversation", lambda u, area_id=None: fake_conv
    )
    monkeypatch.setattr("chat.services.ChatMessage.objects", fake_mgr)
    monkeypatch.setattr("chat.services.ToolExecutionLog.objects", fake_mgr)

    _, _, assistant_msg = run_turn(
        user=SimpleNamespace(id=1),
        message_text="jakie masz dostepne narzędzia",
        area_id=15,
        llm_client=CaptureToolsLLM(),
        mcp_bridge=fake_bridge,
    )
    fake_bridge.list_tools.assert_not_called()
    assert seen_tools == [[]]
    assert assistant_msg.selection_id is None


def test_record_chat_turn_nudges_when_llm_answers_without_tool_call(monkeypatch) -> None:
    """Sprawdza wymuszenie wywołania narzędzia, gdy model odpowiada bez tool_calls.

    Verify chat orchestrator nudges the LLM when it replies without calling any tool.
    """
    from types import SimpleNamespace

    from chat.services import record_chat_turn as run_turn

    class UngroundedThenToolLLM:
        """Atrapa LLM zwracająca najpierw 'Nieznany', a po ponagleniu tool_call.

        Fake LLM replying 'Nieznany' first and emitting a tool_call after nudging.
        """

        def __init__(self) -> None:
            """Inicjalizuje licznik wywołań modelu testowego.

            Initialize the invocation counter for the fake LLM.
            """
            self.calls = 0

        def chat_with_tools(self, messages, tools):
            """Symuluje odpowiedź bez narzędzia, a następnie wywołanie wyszukiwania obiektu.

            Simulate an ungrounded reply followed by a search_features tool call.
            """
            self.calls += 1
            if self.calls == 1:
                return {"message": {"role": "assistant", "content": "Nieznany"}}
            if self.calls == 2:
                return {
                    "message": {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [
                            {
                                "id": "call_stadion_1",
                                "function": {
                                    "name": "search_features",
                                    "arguments": {"area_id": 19, "name_query": "Stadion Narodowy"},
                                },
                            }
                        ],
                    }
                }
            return {
                "message": {
                    "role": "assistant",
                    "content": "Tak, znajduje się tam PGE Narodowy.",
                }
            }

    fake_user_msg = SimpleNamespace(content="czy w tym obszarze znajduje się stadion narodowy?")

    class FakeManager:
        """Lekka atrapa menedżera ORM dla testu wymuszenia narzędzia.

        Lightweight mock ORM manager for ungrounded-reply nudge testing.
        """

        def filter(self, **kwargs):
            """Zwraca samego siebie w łańcuchu zapytań testowych.

            Return self for chained QuerySet filtering.
            """
            return self

        def order_by(self, *args):
            """Zwraca samego siebie bez wykonywania sortowania w bazie.

            Return self without performing database ordering.
            """
            return self

        def __getitem__(self, item):
            """Zwraca pustą historię dla wycinka QuerySet.

            Return an empty history list for QuerySet slicing.
            """
            return []

        def first(self):
            """Zwraca brak wcześniejszej selekcji w wątku.

            Return None indicating no prior selection exists.
            """
            return None

        def create(self, **kwargs):
            """Zwraca wiadomość użytkownika lub atrapę tworzonego rekordu.

            Return the user message or a SimpleNamespace stub for created records.
            """
            if kwargs.get("role") == ChatMessage.Role.USER:
                return fake_user_msg
            return SimpleNamespace(**kwargs)

    fake_manager = FakeManager()
    area = SimpleNamespace(id=19, name="Obszar 9", area_m2=2500000.0)
    fake_conv = SimpleNamespace(id=99, area=area, messages=fake_manager)
    fake_bridge = MagicMock(spec=MCPToolBridge)
    fake_bridge.list_tools.return_value = [
        {"type": "function", "function": {"name": "search_features", "parameters": {}}}
    ]
    fake_bridge.call_tool.return_value = {"total_count": 1, "matched_samples": []}

    monkeypatch.setattr(
        "chat.services.get_or_create_active_conversation", lambda u, area_id=None: fake_conv
    )
    monkeypatch.setattr("chat.services.ChatMessage.objects", FakeManager())
    monkeypatch.setattr("chat.services.ToolExecutionLog.objects", FakeManager())

    _, _, assistant_msg = run_turn(
        user=SimpleNamespace(id=1),
        message_text="czy w tym obszarze znajduje się stadion narodowy?",
        area_id=19,
        llm_client=UngroundedThenToolLLM(),
        mcp_bridge=fake_bridge,
    )
    fake_bridge.call_tool.assert_called_once()
    assert "PGE Narodowy" in assistant_msg.content


def test_sanitize_tool_arguments_maps_aliases_and_clamps_limit() -> None:
    """Sprawdza normalizację aliasów argumentów z LLM i ograniczanie limitu próbek.

    Verify LLM argument alias normalization and sample limit clamping for MCP calls.
    """
    from chat.services import _sanitize_tool_arguments

    cleaned = _sanitize_tool_arguments(
        "search_features",
        {"layers": "places", "query": "Stadion", "limit": 100, "extra": "drop"},
        default_area_id=19,
    )
    assert cleaned == {
        "area_id": 19,
        "layer_name": "places",
        "name_query": "Stadion",
        "limit": 20,
    }


def test_capability_prompt_omits_technical_tool_names_and_area_id() -> None:
    """Sprawdza, że prompt prezentacji możliwości nie zawiera nazw technicznych ani area_id.

    Verify capability-presentation prompt omits internal MCP tool names and area_id.
    """
    from types import SimpleNamespace

    area = SimpleNamespace(id=28, name="Obszar 2", area_m2=123_400.0)
    prompt = _build_system_prompt(area, latest_selection_id=7, capability_overview=True)
    assert "Obszar 2" in prompt
    assert "12.34 ha" in prompt
    assert "select_by_polygon" not in prompt
    assert "search_features" not in prompt
    assert "area_id=28" not in prompt


def test_render_chat_content_formats_markdown_safely() -> None:
    """Sprawdza bezpieczne formatowanie pogrubień, kodu i eskejpowania HTML w czacie.

    Verify safe **bold**, `code`, newline rendering, and HTML escaping in chat bubbles.
    """
    from chat.templatetags.chat_formatting import render_chat_content

    rendered = str(
        render_chat_content("1. **Selekcja** *kursywa* `test`\n<script>alert(1)</script>")
    )
    assert "<strong>Selekcja</strong>" in rendered
    assert "<em>kursywa</em>" in rendered
    assert "<code>test</code>" in rendered
    assert "<br>" in rendered
    assert "<script>" not in rendered
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in rendered


def test_prepare_tool_payload_and_inferred_sort_for_tallest_building() -> None:
    """Sprawdza czyszczenie payloadu narzędzia dla LLM i wnioskowanie sortowania wysokości.

    Verify LLM tool-payload cleanup and building-height sort inference from questions.
    """
    from chat.services import (
        _infer_sort_by_from_question,
        _prepare_tool_payload_for_llm,
        _sanitize_tool_arguments,
    )

    assert _infer_sort_by_from_question("jaki jest adres najwyższego budynku") == "levels_desc"
    assert _infer_sort_by_from_question("pokaż najniższy budynek") == "levels_asc"
    assert _infer_sort_by_from_question("ile budynków tu stoi") is None

    args = _sanitize_tool_arguments(
        "search_features",
        {"sort_by": "highest"},
        default_area_id=29,
    )
    assert args == {"area_id": 29, "sort_by": "levels_desc"}

    raw = {
        "selection_id": 75,
        "area_id": 29,
        "total_count": 2,
        "categories": {"szkoła podstawowa": 2},
        "matched_samples": [
            {
                "id": 10052,
                "lokalny_id": "abc-1",
                "idegib": "1465_1",
                "name": "Szkoła Podstawowa nr 65",
                "building_type": "szkoła podstawowa",
                "levels": 4,
                "addresses": ["ulica Mścisławska 1, 01-647 Warszawa"],
            },
            {
                "id": 9158,
                "name": "",
                "building_type": "unspecified",
                "levels": 2,
                "addresses": [],
            },
        ],
    }
    prepared = _prepare_tool_payload_for_llm("search_features", raw)
    assert "area_id" not in prepared
    assert "selection_id" not in prepared
    assert "categories" not in prepared
    assert prepared["matched_samples"][0]["levels"] == 4
    assert "lokalny_id" not in prepared["matched_samples"][0]
    assert prepared["matched_samples"][1]["building_type"] == "brak określonego typu"
    assert prepared["matched_samples"][1]["name"] == "(brak nazwy w bazie)"
    assert prepared["matched_samples"][1]["addresses"] == ["(brak adresu PRG w bazie)"]

    summary_payload = _prepare_tool_payload_for_llm(
        "select_by_polygon",
        {"selection_id": 88, "area_id": 29, "total_count": 3, "categories": {"unspecified": 3}},
    )
    assert summary_payload["categories"] == {"brak określonego typu": 3}


def test_sanitize_assistant_reply_removes_technical_leaks() -> None:
    """Sprawdza czyszczenie technicznego żargonu narzędzi i ID obszaru z odpowiedzi LLM.

    Verify cleanup of internal tool jargon and database area IDs from assistant replies.
    """
    from types import SimpleNamespace

    from chat.services import _sanitize_assistant_reply

    area = SimpleNamespace(id=30, name="Obszar 3")
    raw = (
        "Wynik funkcji `search_features` dla obszaru o identyfikatorze 30 (Obszar 3) "
        "z sortowaniem (sort_by='levels_desc') wskazuje:\nNajwyższy budynek ma 4 kondygnacje.\n"
        "Pamiętaj, że ta selekcja nie zawiera adresów ani dodatkowych informacji."
    )
    cleaned = _sanitize_assistant_reply(raw, area)
    assert "search_features" not in cleaned
    assert "sort_by" not in cleaned
    assert "identyfikatorze 30" not in cleaned
    assert "selekcja nie zawiera adresów" not in cleaned
    assert "Najwyższy budynek ma 4 kondygnacje." in cleaned


def test_sanitize_drops_placeholder_filters_and_orchestrator_stops_repeat_loops(
    monkeypatch,
) -> None:
    """Sprawdza usuwanie placeholderów z filtrów oraz przerwanie pętli powtarzanych wywołań.

    Verify placeholder filter cleanup and breaking duplicate tool-call retry loops.
    """
    from types import SimpleNamespace

    from chat.services import _sanitize_tool_arguments
    from chat.services import record_chat_turn as run_turn

    cleaned = _sanitize_tool_arguments(
        "select_by_polygon",
        {"area_id": 10, "name_query": "brak określonego typu", "building_type": "wszystkie"},
    )
    assert cleaned == {"area_id": 10}

    class RepeatingToolLLM:
        """Atrapa LLM ponawiająca identyczne wywołanie narzędzia, aż znikną definicje tools.

        Fake LLM repeating the same tool call until tools list is cleared.
        """

        def __init__(self) -> None:
            """Inicjalizuje licznik rund testowego modelu.

            Initialize round counter for the repeating fake LLM.
            """
            self.calls = 0

        def chat_with_tools(self, messages, tools):
            """Zwraca dwukrotnie ten sam tool_call, a po wyłączeniu tools odpowiedź tekstową.

            Emit the same tool call twice, then return final text when tools are disabled.
            """
            self.calls += 1
            if tools:
                return {
                    "message": {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [
                            {
                                "id": f"c_{self.calls}",
                                "function": {
                                    "name": "select_by_polygon",
                                    "arguments": {"area_id": 5},
                                },
                            }
                        ],
                    }
                }
            return {"message": {"role": "assistant", "content": "W obszarze jest 9 obiektów."}}

    class FakeMgr:
        """Minimalna atrapa menedżera ORM dla testu deduplikacji wywołań narzędzi.

        Minimal mock ORM manager for testing duplicate tool-call prevention.
        """

        def filter(self, **kwargs):
            """Zwraca samego siebie w łańcuchu zapytań.

            Return self for chained filtering.
            """
            return self

        def order_by(self, *args):
            """Zwraca samego siebie bez sortowania.

            Return self without ordering.
            """
            return self

        def __getitem__(self, item):
            """Zwraca pustą historię czatu.

            Return empty chat history.
            """
            return []

        def first(self):
            """Zwraca brak wcześniejszej selekcji.

            Return None indicating no prior selection exists.
            """
            return None

        def create(self, **kwargs):
            """Zwraca prosty obiekt zastępczy utworzonego rekordu.

            Return a SimpleNamespace stub representing the created row.
            """
            return SimpleNamespace(**kwargs)

    area = SimpleNamespace(id=5, name="Obszar 3", area_m2=29000.0)
    conv = SimpleNamespace(id=55, area=area, messages=FakeMgr())
    bridge = MagicMock(spec=MCPToolBridge)
    bridge.list_tools.return_value = [
        {"type": "function", "function": {"name": "select_by_polygon", "parameters": {}}}
    ]
    bridge.call_tool.return_value = {
        "selection_id": 1,
        "total_count": 9,
        "categories": {"magazyn": 9},
    }

    monkeypatch.setattr(
        "chat.services.get_or_create_active_conversation", lambda u, area_id=None: conv
    )
    monkeypatch.setattr("chat.services.ChatMessage.objects", FakeMgr())
    monkeypatch.setattr("chat.services.ToolExecutionLog.objects", FakeMgr())

    _, _, assistant_msg = run_turn(
        user=SimpleNamespace(id=1),
        message_text="jakie typy obiektów się tu znajdują",
        area_id=5,
        llm_client=RepeatingToolLLM(),
        mcp_bridge=bridge,
    )
    bridge.call_tool.assert_called_once()
    assert assistant_msg.content == "W obszarze jest 9 obiektów."


def test_orchestrator_nudges_once_when_reply_after_tool_is_empty(monkeypatch) -> None:
    """Sprawdza ponaglenie o wygenerowanie tekstu, gdy model zwróci pusty content po narzędziu.

    Verify chat orchestrator nudges the LLM once when post-tool assistant reply is empty.
    """
    from types import SimpleNamespace

    from chat.services import record_chat_turn as run_turn

    class EmptyThenTextLLM:
        """Atrapa LLM zwracająca wywołanie narzędzia, potem pusty ciąg, a następnie odpowiedź.

        Fake LLM returning tool call, empty content, then final text after prompt nudge.
        """

        def __init__(self) -> None:
            """Inicjalizuje licznik rund testowego modelu.

            Initialize invocation counter for EmptyThenTextLLM.
            """
            self.calls = 0

        def chat_with_tools(self, messages, tools):
            """Symuluje pustą odpowiedź po tool_calls oraz poprawną odpowiedź po ponagleniu.

            Simulate an empty reply after tool execution followed by a valid summary.
            """
            self.calls += 1
            if self.calls == 1:
                return {
                    "message": {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [
                            {
                                "id": "call_empty_1",
                                "function": {
                                    "name": "select_by_polygon",
                                    "arguments": {"area_id": 5},
                                },
                            }
                        ],
                    }
                }
            if self.calls == 2:
                return {"message": {"role": "assistant", "content": ""}}
            return {"message": {"role": "assistant", "content": "Obszar zawiera 9 obiektów."}}

    class FakeMgr:
        """Minimalna atrapa menedżera ORM dla testu pustej odpowiedzi po narzędziu.

        Minimal mock ORM manager for testing empty post-tool reply recovery.
        """

        def filter(self, **kwargs):
            """Zwraca samego siebie w łańcuchu zapytań.

            Return self for chained filtering.
            """
            return self

        def order_by(self, *args):
            """Zwraca samego siebie bez sortowania.

            Return self without ordering.
            """
            return self

        def __getitem__(self, item):
            """Zwraca pustą historię czatu.

            Return empty chat history.
            """
            return []

        def first(self):
            """Zwraca brak wcześniejszej selekcji.

            Return None indicating no prior selection exists.
            """
            return None

        def create(self, **kwargs):
            """Zwraca prosty obiekt zastępczy utworzonego rekordu.

            Return a SimpleNamespace stub representing the created row.
            """
            return SimpleNamespace(**kwargs)

    area = SimpleNamespace(id=5, name="Obszar 3", area_m2=29000.0)
    conv = SimpleNamespace(id=56, area=area, messages=FakeMgr())
    bridge = MagicMock(spec=MCPToolBridge)
    bridge.list_tools.return_value = [
        {"type": "function", "function": {"name": "select_by_polygon", "parameters": {}}}
    ]
    bridge.call_tool.return_value = {
        "selection_id": 2,
        "total_count": 9,
        "categories": {"magazyn": 9},
    }

    monkeypatch.setattr(
        "chat.services.get_or_create_active_conversation", lambda u, area_id=None: conv
    )
    monkeypatch.setattr("chat.services.ChatMessage.objects", FakeMgr())
    monkeypatch.setattr("chat.services.ToolExecutionLog.objects", FakeMgr())

    _, _, assistant_msg = run_turn(
        user=SimpleNamespace(id=1),
        message_text="jakie typy obiektów się tu znajdują",
        area_id=5,
        llm_client=EmptyThenTextLLM(),
        mcp_bridge=bridge,
    )
    assert assistant_msg.content == "Obszar zawiera 9 obiektów."


def test_orchestrator_redirects_height_question_from_count_to_search(monkeypatch) -> None:
    """Sprawdza korektę błędnego wyboru count_features przy pytaniu o najwyższy budynek.

    Verify orchestrator redirects count_features to sorted search_features on height queries.
    """
    from types import SimpleNamespace

    from chat.services import record_chat_turn as run_turn

    class WrongToolLLM:
        """Atrapa LLM wybierająca count_features zamiast search_features dla pytania o wysokość.

        Fake LLM choosing count_features instead of search_features on a height question.
        """

        def __init__(self) -> None:
            """Inicjalizuje licznik wywołań testowego modelu.

            Initialize round counter for WrongToolLLM.
            """
            self.calls = 0

        def chat_with_tools(self, messages, tools):
            """Symuluje błędny wybór count_features w pierwszej rundzie i odpowiedź w drugiej.

            Simulate wrong count_features selection in round 1 followed by text reply.
            """
            self.calls += 1
            if self.calls == 1:
                return {
                    "message": {
                        "role": "assistant",
                        "content": "",
                        "tool_calls": [
                            {
                                "id": "c_h1",
                                "function": {
                                    "name": "count_features",
                                    "arguments": {"area_id": 29},
                                },
                            }
                        ],
                    }
                }
            return {
                "message": {
                    "role": "assistant",
                    "content": "Najwyższy budynek to Szkoła Podstawowa nr 65 (4 kondygnacje).",
                }
            }

    class FakeMgr:
        """Minimalna atrapa menedżera ORM dla testu korekty narzędzia wysokości.

        Minimal mock ORM manager for testing height-tool redirection.
        """

        def filter(self, **kwargs):
            """Zwraca samego siebie w łańcuchu zapytań.

            Return self for chained filtering.
            """
            return self

        def order_by(self, *args):
            """Zwraca samego siebie bez sortowania.

            Return self without ordering.
            """
            return self

        def __getitem__(self, item):
            """Zwraca pustą historię czatu.

            Return empty chat history.
            """
            return []

        def first(self):
            """Zwraca brak wcześniejszej selekcji.

            Return None indicating no prior selection exists.
            """
            return None

        def create(self, **kwargs):
            """Zwraca prosty obiekt zastępczy utworzonego rekordu.

            Return a SimpleNamespace stub representing the created row.
            """
            return SimpleNamespace(**kwargs)

    area = SimpleNamespace(id=29, name="Obszar 3", area_m2=29000.0)
    conv = SimpleNamespace(id=57, area=area, messages=FakeMgr())
    bridge = MagicMock(spec=MCPToolBridge)
    bridge.list_tools.return_value = [
        {"type": "function", "function": {"name": "search_features", "parameters": {}}}
    ]
    bridge.call_tool.return_value = {
        "selection_id": 9,
        "total_count": 9,
        "matched_samples": [
            {
                "name": "Szkoła Podstawowa nr 65",
                "building_type": "szkoła podstawowa",
                "levels": 4,
                "addresses": ["ulica Mścisławska 1, 01-647 Warszawa"],
            }
        ],
    }

    monkeypatch.setattr(
        "chat.services.get_or_create_active_conversation", lambda u, area_id=None: conv
    )
    monkeypatch.setattr("chat.services.ChatMessage.objects", FakeMgr())
    monkeypatch.setattr("chat.services.ToolExecutionLog.objects", FakeMgr())

    _, _, assistant_msg = run_turn(
        user=SimpleNamespace(id=1),
        message_text="jaki jest adres najwyższego budynku",
        area_id=29,
        llm_client=WrongToolLLM(),
        mcp_bridge=bridge,
    )
    bridge.call_tool.assert_called_once_with(
        user_id=1,
        name="search_features",
        arguments={"area_id": 29, "sort_by": "levels_desc", "limit": 1},
    )
    assert "Szkoła Podstawowa nr 65" in assistant_msg.content


def test_build_default_pydantic_model_configures_ollama_provider(settings) -> None:
    """Sprawdza konfigurację modelu Pydantic AI (OpenAIChatModel + OllamaProvider + /v1).

    Verify build_default_pydantic_model configures OpenAIChatModel with OllamaProvider /v1.
    """
    from pydantic_ai.models.openai import OpenAIChatModel

    from chat.agent import _ollama_openai_base_url, build_default_pydantic_model

    assert _ollama_openai_base_url("http://127.0.0.1:11434") == "http://127.0.0.1:11434/v1"
    assert _ollama_openai_base_url("http://localhost:11434/v1") == "http://localhost:11434/v1"

    settings.OLLAMA_BASE_URL = "http://127.0.0.1:11434"
    settings.OLLAMA_MODEL = "qwen3:1.7b"
    settings.OLLAMA_NUM_CTX = 8192
    model = build_default_pydantic_model()
    assert isinstance(model, OpenAIChatModel)
    assert model.model_name == "qwen3:1.7b"
    assert model.settings["extra_body"] == {"options": {"num_ctx": 8192}}


def test_pydantic_ai_agent_executes_tool_aliases_and_skips_capability_tools(monkeypatch) -> None:
    """Sprawdza orkiestrację agenta Pydantic AI z aliasami narzędzi i bramkowaniem pytań.

    Verify Pydantic AI agent orchestration, alias tolerance, and capability tool gating.
    """
    from types import SimpleNamespace

    from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart
    from pydantic_ai.models.function import FunctionModel

    from chat.services import record_chat_turn as run_turn

    class FakeMgr:
        """Minimalna atrapa menedżera ORM dla testów agenta Pydantic AI.

        Minimal mock ORM manager for Pydantic AI agent orchestration tests.
        """

        def filter(self, **kwargs):
            """Zwraca samego siebie w łańcuchu zapytań.

            Return self for chained QuerySet filtering.
            """
            return self

        def order_by(self, *args):
            """Zwraca samego siebie bez sortowania.

            Return self without ordering.
            """
            return self

        def __getitem__(self, item):
            """Zwraca pustą historię czatu.

            Return empty chat history.
            """
            return []

        def first(self):
            """Zwraca brak wcześniejszej selekcji.

            Return None indicating no prior selection exists.
            """
            return None

        def create(self, **kwargs):
            """Zwraca prosty obiekt zastępczy utworzonego rekordu.

            Return a SimpleNamespace stub representing the created row.
            """
            return SimpleNamespace(**kwargs)

    area = SimpleNamespace(id=29, name="Obszar 3", area_m2=29000.0)
    conv = SimpleNamespace(id=77, area=area, messages=FakeMgr())
    bridge = MagicMock(spec=MCPToolBridge)
    bridge.call_tool.return_value = {
        "selection_id": 88,
        "total_count": 9,
        "matched_samples": [
            {
                "name": "Szkoła Podstawowa nr 65",
                "building_type": "szkoła podstawowa",
                "levels": 4,
                "addresses": ["ulica Mścisławska 1, 01-647 Warszawa"],
            }
        ],
    }

    monkeypatch.setattr(
        "chat.services.get_or_create_active_conversation", lambda u, area_id=None: conv
    )
    monkeypatch.setattr("chat.services.ChatMessage.objects", FakeMgr())
    monkeypatch.setattr("chat.services.ToolExecutionLog.objects", FakeMgr())

    seen_schemas: list[list[str]] = []
    calls = 0

    def height_fn(messages, info):
        """Symuluje wywołanie search_features z aliasami i odbiór końcowej odpowiedzi.

        Simulate search_features call with LLM aliases followed by final text summary.
        """
        nonlocal calls
        calls += 1
        seen_schemas.append([t.name for t in info.function_tools])
        if calls == 1:
            return ModelResponse(
                parts=[
                    ToolCallPart(
                        "search_features",
                        {"area_id": 29, "layers": "buildings", "sorted_by": None},
                    )
                ]
            )
        return ModelResponse(
            parts=[
                TextPart("Najwyższy budynek to Szkoła Podstawowa nr 65 przy ul. Mścisławskiej 1.")
            ]
        )

    _, _, assistant_msg = run_turn(
        user=SimpleNamespace(id=1),
        message_text="jaki jest adres najwyższego budynku",
        area_id=29,
        mcp_bridge=bridge,
        agent_model=FunctionModel(height_fn),
    )
    assert seen_schemas[0] == ["search_features"]
    assert seen_schemas[1] == []
    assert assistant_msg.selection_id == 88
    assert "Szkoła Podstawowa nr 65" in assistant_msg.content
    bridge.call_tool.assert_called_once_with(
        user_id=1,
        name="search_features",
        arguments={"area_id": 29, "layer_name": "buildings", "limit": 1, "sort_by": "levels_desc"},
    )

    cap_tools: list[list[str]] = []

    def capability_fn(messages, info):
        """Rejestruje brak narzędzi w turze prezentacji możliwości agenta.

        Capture empty tool definitions during capability overview turns.
        """
        cap_tools.append([t.name for t in info.function_tools])
        return ModelResponse(parts=[TextPart("Mogę analizować obszary BDOT10k i PRG.")])

    _, _, cap_msg = run_turn(
        user=SimpleNamespace(id=1),
        message_text="jakie masz narzędzia",
        area_id=29,
        mcp_bridge=bridge,
        agent_model=FunctionModel(capability_fn),
    )
    assert cap_tools == [[]]
    assert cap_msg.selection_id is None


def test_pydantic_ai_agent_stops_duplicate_calls_and_maps_usage_limit(
    monkeypatch, settings
) -> None:
    """Sprawdza zatrzymanie powtarzanych wywołań przez prepare i mapowanie UsageLimitExceeded.

    Verify duplicate tool-call stopping via prepare hook and UsageLimitExceeded mapping.
    """
    from types import SimpleNamespace

    from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart
    from pydantic_ai.models.function import FunctionModel

    from chat.services import record_chat_turn as run_turn

    class FakeMgr:
        """Minimalna atrapa menedżera ORM dla testu limitów agenta Pydantic AI.

        Minimal mock ORM manager for testing Pydantic AI usage limits and duplicate gating.
        """

        def filter(self, **kwargs):
            """Zwraca samego siebie w łańcuchu zapytań.

            Return self for chained QuerySet filtering.
            """
            return self

        def order_by(self, *args):
            """Zwraca samego siebie bez sortowania.

            Return self without ordering.
            """
            return self

        def __getitem__(self, item):
            """Zwraca pustą historię czatu.

            Return empty chat history.
            """
            return []

        def first(self):
            """Zwraca brak wcześniejszej selekcji.

            Return None indicating no prior selection exists.
            """
            return None

        def create(self, **kwargs):
            """Zwraca prosty obiekt zastępczy utworzonego rekordu.

            Return a SimpleNamespace stub representing the created row.
            """
            return SimpleNamespace(**kwargs)

    area = SimpleNamespace(id=29, name="Obszar 3", area_m2=29000.0)
    conv = SimpleNamespace(id=78, area=area, messages=FakeMgr())
    bridge = MagicMock(spec=MCPToolBridge)
    bridge.call_tool.return_value = {
        "selection_id": 12,
        "total_count": 9,
        "categories": {"magazyn": 9},
    }

    monkeypatch.setattr(
        "chat.services.get_or_create_active_conversation", lambda u, area_id=None: conv
    )
    monkeypatch.setattr("chat.services.ChatMessage.objects", FakeMgr())
    monkeypatch.setattr("chat.services.ToolExecutionLog.objects", FakeMgr())

    dup_calls = 0

    def duplicate_fn(messages, info):
        """Wywołuje dwukrotnie to samo narzędzie, aż prepare wyłączy kolejne narzędzia.

        Call the same tool twice until prepare disables further tool calls.
        """
        nonlocal dup_calls
        dup_calls += 1
        if info.function_tools:
            return ModelResponse(parts=[ToolCallPart("select_by_polygon", {"area_id": 29})])
        return ModelResponse(parts=[TextPart("W obszarze jest 9 obiektów.")])

    _, _, dup_msg = run_turn(
        user=SimpleNamespace(id=1),
        message_text="jakie typy obiektów się tu znajdują",
        area_id=29,
        mcp_bridge=bridge,
        agent_model=FunctionModel(duplicate_fn),
    )
    bridge.call_tool.assert_called_once()
    assert dup_msg.content == "W obszarze jest 9 obiektów."

    settings.MAX_TOOL_CALL_ROUNDS = 1
    loop_idx = 0

    def limit_fn(messages, info):
        """Wywołuje unikalne argumenty w każdej rundzie, by przekroczyć tool_calls_limit.

        Emit distinct arguments each round to trigger UsageLimitExceeded.
        """
        nonlocal loop_idx
        loop_idx += 1
        return ModelResponse(
            parts=[
                ToolCallPart("count_features", {"area_id": 29, "building_type": f"typ_{loop_idx}"})
            ]
        )

    _, _, limit_msg = run_turn(
        user=SimpleNamespace(id=1),
        message_text="ile jest budynków",
        area_id=29,
        mcp_bridge=bridge,
        agent_model=FunctionModel(limit_fn),
    )
    assert "Osiągnięto limit wywołań narzędzi GIS" in limit_msg.content


def test_generic_building_placeholders_and_summarize_selection_gating(monkeypatch) -> None:
    """Sprawdza usuwanie ogólnych filtrów typu 'budynki' i ukrywanie summarize_selection.

    Verify generic building_type placeholders are stripped and summarize_selection is gated.
    """
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    from pydantic_ai import RunContext, ToolDefinition
    from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart
    from pydantic_ai.models.function import FunctionModel
    from pydantic_ai.usage import RunUsage

    from chat.agent import GisAgentDeps, _prepare_gis_tool
    from chat.services import _sanitize_tool_arguments, _should_nudge_for_tool_call
    from chat.services import record_chat_turn as run_turn

    cleaned = _sanitize_tool_arguments(
        "search_features",
        {"area_id": 50, "building_type": "budynki", "name_query": "Okopowa 59"},
    )
    assert cleaned == {"area_id": 50, "name_query": "Okopowa 59"}
    assert _sanitize_tool_arguments(
        "count_features",
        {"area_id": 51, "building_type": "unspecified"},
    ) == {"area_id": 51}
    assert _should_nudge_for_tool_call("Wysyłam zapytanie do narzędzia search_features...") is True

    area = SimpleNamespace(id=50, name="Obszar 8", area_m2=5000.0)
    conv = SimpleNamespace(id=1, area=area)
    tool_def = ToolDefinition(name="summarize_selection", description="Podsumuj")
    deps_no_sel = GisAgentDeps(
        user=SimpleNamespace(id=1),
        conversation=conv,
        bridge=MagicMock(),
        prior_selection_id=None,
    )
    ctx_no_sel = RunContext(
        deps=deps_no_sel,
        model=FunctionModel(lambda m, i: ModelResponse(parts=[TextPart("ok")])),
        usage=RunUsage(),
    )
    assert _prepare_gis_tool(ctx_no_sel, tool_def) is None

    deps_with_sel = GisAgentDeps(
        user=SimpleNamespace(id=1),
        conversation=conv,
        bridge=MagicMock(),
        prior_selection_id=123,
    )
    ctx_with_sel = RunContext(
        deps=deps_with_sel,
        model=FunctionModel(lambda m, i: ModelResponse(parts=[TextPart("ok")])),
        usage=RunUsage(),
    )
    assert _prepare_gis_tool(ctx_with_sel, tool_def) is tool_def

    class FakeMgr:
        """Minimalna atrapa ORM na potrzeby testu bez bazy danych.

        Minimal ORM manager stub for database-free orchestrator testing.
        """

        def filter(self, **kwargs):
            return self

        def order_by(self, *args):
            return self

        def __getitem__(self, item):
            return []

        def first(self):
            return None

        def create(self, **kwargs):
            return SimpleNamespace(id=1, **kwargs)

    conv = SimpleNamespace(id=1, area=area, messages=FakeMgr())
    bridge = MagicMock()
    bridge.call_tool.return_value = {
        "selection_id": 77,
        "area_id": 50,
        "total_count": 1,
        "matched_samples": [
            {
                "name": "AEH",
                "building_type": "szkoła wyższa",
                "levels": 7,
                "addresses": ["ul. Okopowa 59"],
            }
        ],
    }
    monkeypatch.setattr(
        "chat.services.get_or_create_active_conversation", lambda u, area_id=None: conv
    )
    monkeypatch.setattr("chat.services.ChatMessage.objects", FakeMgr())
    monkeypatch.setattr("chat.services.ToolExecutionLog.objects", FakeMgr())

    step = 0

    def leak_then_summary_fn(messages, info):
        nonlocal step
        step += 1
        if step == 1:
            return ModelResponse(
                parts=[
                    ToolCallPart(
                        "search_features",
                        {"area_id": 50, "building_type": "unspecified", "sort_by": "levels_desc"},
                    )
                ]
            )
        if step == 2:
            return ModelResponse(
                parts=[TextPart("Wysyłam zapytanie do narzędzia search_features...")]
            )
        return ModelResponse(parts=[TextPart("Najwyższy budynek to AEH (7 kondygnacji).")])

    _, _, final_msg = run_turn(
        user=SimpleNamespace(id=1),
        message_text="który budynek jest najwyższy",
        area_id=50,
        mcp_bridge=bridge,
        agent_model=FunctionModel(leak_then_summary_fn),
    )
    bridge.call_tool.assert_called_once_with(
        user_id=1,
        name="search_features",
        arguments={"area_id": 50, "layer_name": "buildings", "sort_by": "levels_desc", "limit": 1},
    )
    assert "Najwyższy budynek to AEH" in final_msg.content


def test_conversational_and_meta_questions_do_not_force_gis_tools(monkeypatch) -> None:
    """Sprawdza, że pytania ogólne i o model nie wymuszają wywołania narzędzia GIS.

    Verify conversational and meta questions reply naturally without forcing a GIS tool call.
    """
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    from pydantic_ai.messages import ModelResponse, TextPart
    from pydantic_ai.models.function import FunctionModel

    from chat.services import _should_enforce_gis_tool
    from chat.services import record_chat_turn as run_turn

    assert not _should_enforce_gis_tool("jakim jesteś modelem?", "Działam na modelu qwen3:1.7b.")
    assert not _should_enforce_gis_tool(
        "co to jest BDOT10k?",
        "BDOT10k to Baza Danych Obiektów Topograficznych.",
    )
    assert _should_enforce_gis_tool("ile jest budynków w obszarze?", "Nie wiem.")

    class FakeMgr:
        """Minimalna atrapa ORM dla testu rozmowy konwersacyjnej bez narzędzi.

        Minimal ORM stub for testing conversational turns without tool enforcement.
        """

        def filter(self, **kwargs):
            return self

        def order_by(self, *args):
            return self

        def __getitem__(self, item):
            return []

        def first(self):
            return None

        def create(self, **kwargs):
            return SimpleNamespace(id=1, **kwargs)

    area = SimpleNamespace(id=50, name="Obszar 10", area_m2=5000.0)
    conv = SimpleNamespace(id=1, area=area, messages=FakeMgr())
    bridge = MagicMock()
    monkeypatch.setattr(
        "chat.services.get_or_create_active_conversation", lambda u, area_id=None: conv
    )
    monkeypatch.setattr("chat.services.ChatMessage.objects", FakeMgr())
    monkeypatch.setattr("chat.services.ToolExecutionLog.objects", FakeMgr())

    seen_calls = 0

    def chat_fn(messages, info):
        nonlocal seen_calls
        seen_calls += 1
        assert [t.name for t in info.function_tools]
        return ModelResponse(parts=[TextPart("Jestem asystentem GIS na modelu qwen3:1.7b.")])

    _, _, reply_msg = run_turn(
        user=SimpleNamespace(id=1),
        message_text="jakim jesteś modelem?",
        area_id=50,
        mcp_bridge=bridge,
        agent_model=FunctionModel(chat_fn),
    )
    assert seen_calls == 1
    bridge.call_tool.assert_not_called()
    assert reply_msg.selection_id is None
    assert "qwen3:1.7b" in reply_msg.content
