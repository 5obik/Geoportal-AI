"""Serwis orkiestracji czatu łączący stan rozmowy, adapter LLM i narzędzia MCP.

Chat orchestration service coordinating conversation state, LLM adapter, and MCP tools.
"""

import json
import re
import time
from typing import Any

from django.conf import settings

from chat.llm.base import LLMClient, LLMServiceError
from chat.llm.ollama import OllamaClient
from chat.mcp_bridge import MCPToolBridge
from chat.models import ChatMessage, Conversation, ToolExecutionLog
from gis.models import UserArea

MAX_HISTORY_MESSAGES = 10
MAX_LLM_SAMPLE_ITEMS = 10
_TOOL_ALLOWED_KEYS: dict[str, frozenset[str]] = {
    "select_by_polygon": frozenset({"area_id", "layer_name", "building_type", "name_query"}),
    "search_features": frozenset(
        {"area_id", "layer_name", "building_type", "name_query", "sort_by", "limit"}
    ),
    "count_features": frozenset({"area_id", "selection_id", "building_type"}),
    "summarize_selection": frozenset({"selection_id"}),
    "calculate_area": frozenset({"area_id"}),
}
_NOISE_SAMPLE_KEYS = frozenset(
    {"id", "lokalny_id", "idegib", "kod_kst", "kategoria_istnienia", "funkcja_ogolna"}
)
_PLACEHOLDER_FILTER_VALUES = frozenset(
    {
        "brak określonego typu",
        "brak okreslonego typu",
        "wszystkie",
        "all",
        "brak",
        "none",
        "null",
        "unspecified",
        "budynek",
        "budynki",
        "building",
        "buildings",
        "obiekt",
        "obiekty",
    }
)
_SORT_BY_ALIASES: dict[str, str] = {
    "levels_desc": "levels_desc",
    "levels_asc": "levels_asc",
    "relevance": "relevance",
    "highest": "levels_desc",
    "tallest": "levels_desc",
    "max_levels": "levels_desc",
    "levels": "levels_desc",
    "desc": "levels_desc",
    "lowest": "levels_asc",
    "shortest": "levels_asc",
    "min_levels": "levels_asc",
    "asc": "levels_asc",
}
_HIGHEST_BUILDING_RE = re.compile(
    r"\b(?:najwyższ\w*|najwyzsz\w*|najwięcej\s+(?:pięter|kondygnacj\w*)|"
    r"najwiecej\s+(?:pieter|kondygnacj\w*))\b",
    re.IGNORECASE,
)
_LOWEST_BUILDING_RE = re.compile(
    r"\b(?:najniższ\w*|najnizsz\w*|najmniej\s+(?:pięter|kondygnacj\w*)|"
    r"najmniej\s+(?:pieter|kondygnacj\w*))\b",
    re.IGNORECASE,
)
THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", re.DOTALL)
_TOOL_MARKUP_RE = re.compile(r"<tool_(?:call|response)>.*?</tool_(?:call|response)>", re.DOTALL)
_TOOL_LEAK_MARKERS = (
    "select_by_polygon",
    "count_features",
    "search_features",
    "summarize_selection",
    "calculate_area",
    "select by polygon",
    "wywołuję narzędzie",
    "wywołuję je",
    "teraz wywołuję",
    "wysyłam zapytanie",
    "przesyłam zapytanie",
    "potrzebuję wywołać",
    "możesz wywołać",
    "użyj narzędzia",
    "nie mogę podać liczby",
    "brak wybranej selekcji",
    "nie ma jeszcze żadnej wybranej selekcji",
)
_ASSISTANT_ERROR_PREFIXES = (
    "Asystent AI jest chwilowo niedostępny:",
    "Wystąpił błąd podczas komunikacji z narzędziami GIS:",
    "Osiągnięto limit wywołań narzędzi GIS w jednej odpowiedzi.",
    "Nie udało się wygenerować odpowiedzi tekstowej na podstawie wyników.",
)
_CAPABILITY_QUERY_RE = re.compile(
    r"\b(jakie\s+(?:masz|posiadasz|są)\s+(?:twoje\s+)?(?:dostępne\s+|dostepne\s+)?"
    r"(?:narzędzia|narzedzia|funkcje|funkcjonalności|funkcjonalnosci|możliwości|mozliwosci|analizy)|"
    r"jakie\s+(?:narzędzia|narzedzia|funkcje|możliwości|mozliwosci)\s+(?:masz|posiadasz)|"
    r"co\s+(?:potrafisz|umiesz)|w\s+czym\s+(?:możesz|mozesz)\s+pomóc)\b",
    re.IGNORECASE,
)
_TRIVIAL_GREETING_RE = re.compile(
    r"^\s*(?:cześć|czesc|hej|witaj|dzień dobry|dzien dobry|"
    r"dziękuję|dziekuje|dzięki|dzieki|ok|super|superowo)[\s!.,?]*$",
    re.IGNORECASE,
)
_CONCEPTUAL_OR_META_RE = re.compile(
    r"^\s*(?:co\s+to\s+(?:jest|są|sa|znaczy)|czym\s+(?:jest|są|sa)|kim\s+(?:jesteś|jestes)|"
    r"jakim\s+(?:jesteś|jestes)\s+modelem|jaki\s+(?:to|jesteś|jestes)\s+model|"
    r"na\s+jakim\s+modelu|jak\s+(?:się|sie)\s+nazywasz|jak\s+masz\s+na\s+imi[eę])\b",
    re.IGNORECASE,
)
_GIS_DATA_QUERY_RE = re.compile(
    r"\b("
    r"budynk\w*|obiekt\w*|miejsc\w*|zabudow\w*|adres\w*|ulic\w*|kondygnacj\w*|piętr\w*|pietr\w*|"
    r"powierzchni\w*|hektar\w*|metr\w*|obszar\w*|poligon\w*|selekcj\w*|kategori\w*|"
    r"najwyższ\w*|najwyzsz\w*|najniższ\w*|najnizsz\w*|"
    r"ile\b|policz\w*|zlicz\w*|podsumuj\w*|wyszukaj\w*|znajd[źz]\w*|sprawd[źz]\w*|poka[żz]\w*|"
    r"czy\s+(?:w\s+tym\s+obszarze|tu|tutaj|są|sa|jest|znajduje\s+się|znajdują\s+się|stoi|istnieje)|"
    r"szkoł\w*|szkol\w*|sklep\w*|park\w*|stadion\w*|pomnik\w*|stacj\w*|metro\w*|muze\w*|"
    r"kościoł\w*|kosciol\w*|szpital\w*|restauracj\w*|garaż\w*|garaz\w*|biur\w*|dom\w*|blok\w*|"
    r"co\s+(?:ciekawego|tu\s+jest)"
    r")\b",
    re.IGNORECASE,
)
_UNGROUNDED_REPLY_RE = re.compile(
    r"^\s*(?:nieznany|nie\s+wiem|brak\s+danych|nie\s+mam\s+dostępu)[\s.!]*$",
    re.IGNORECASE,
)


def _is_capability_question(message_text: str) -> bool:
    """Zwraca True, gdy użytkownik pyta o możliwości lub listę dostępnych narzędzi asystenta.

    Return True when the user asks what tools or capabilities the assistant supports.
    """
    return bool(_CAPABILITY_QUERY_RE.search(message_text))


def _is_trivial_greeting(message_text: str) -> bool:
    """Zwraca True wyłącznie dla krótkich powitań i podziękowań niewymagających zapytań GIS.

    Return True only for short social greetings or thanks needing no GIS query.
    """
    return bool(_TRIVIAL_GREETING_RE.match(message_text))


def _should_nudge_for_tool_call(reply_text: str) -> bool:
    """Wykrywa tekstowe zapowiedzi wywołania narzędzi lub odmowy zamiast użycia tool_calls.

    Detect prose tool-call descriptions or refusals instead of tool_calls.
    """
    normalized = reply_text.lower()
    return any(marker in normalized for marker in _TOOL_LEAK_MARKERS)


def _should_enforce_gis_tool(message_text: str, candidate_reply: str) -> bool:
    """Określa, czy odpowiedź bez wywołania narzędzia wymaga ponaglenia agenta GIS.

    Return True when a GIS data query or leaked/ungrounded reply requires nudging for tool_calls.
    """
    if _should_nudge_for_tool_call(candidate_reply):
        return True
    if _is_trivial_greeting(message_text) or _CONCEPTUAL_OR_META_RE.search(message_text):
        return False
    if _UNGROUNDED_REPLY_RE.match(candidate_reply.strip()):
        return True
    return bool(_GIS_DATA_QUERY_RE.search(message_text))


def _compact_tool_result_for_llm(result: dict[str, Any]) -> dict[str, Any]:
    """Usuwa puste i techniczne pola próbek, aby wynik narzędzia mieścił się w kontekście LLM.

    Strip empty and noisy technical sample fields so tool output fits compact LLM context.
    """
    samples = result.get("matched_samples")
    if not isinstance(samples, list):
        return result
    compact_samples: list[dict[str, Any]] = []
    for item in samples[:MAX_LLM_SAMPLE_ITEMS]:
        if isinstance(item, dict):
            compact_item = {
                k: v
                for k, v in item.items()
                if k not in _NOISE_SAMPLE_KEYS and v not in (None, "", {}, [])
            }
            if compact_item.get("funkcja_szczegolowa") == compact_item.get("building_type"):
                compact_item.pop("funkcja_szczegolowa", None)
            compact_samples.append(compact_item)
    compacted = dict(result)
    compacted["matched_samples"] = compact_samples
    if len(samples) > MAX_LLM_SAMPLE_ITEMS:
        compacted["samples_omitted"] = len(samples) - MAX_LLM_SAMPLE_ITEMS
    return compacted


def _prepare_tool_payload_for_llm(tool_name: str, result: dict[str, Any]) -> dict[str, Any]:
    """Przygotowuje oczyszczony payload narzędzia bez szumu ID i zbędnych podsumowań.

    Prepare a focused tool payload for the LLM without internal IDs or distracting summaries.
    """
    payload = dict(_compact_tool_result_for_llm(result))
    payload.pop("area_id", None)
    payload.pop("selection_id", None)

    categories = payload.get("categories")
    if isinstance(categories, dict) and "unspecified" in categories:
        remapped: dict[str, Any] = {}
        for key, value in categories.items():
            label = "brak określonego typu" if key == "unspecified" else key
            remapped[label] = remapped.get(label, 0) + value
        payload["categories"] = remapped

    samples = payload.get("matched_samples")
    if isinstance(samples, list) and samples:
        if tool_name == "search_features":
            payload.pop("categories", None)
        normalized_samples: list[dict[str, Any]] = []
        for item in samples:
            entry = dict(item)
            if entry.get("building_type") == "unspecified":
                entry["building_type"] = "brak określonego typu"
            if tool_name == "search_features":
                if not entry.get("name") and not entry.get("informacja_dodatkowa"):
                    entry["name"] = "(brak nazwy w bazie)"
                if not entry.get("addresses") and "category" not in entry:
                    entry["addresses"] = ["(brak adresu PRG w bazie)"]
            normalized_samples.append(entry)
        payload["matched_samples"] = normalized_samples
    return payload


def _sanitize_assistant_reply(text: str, area: UserArea | None = None) -> str:
    """Usuwa z odpowiedzi LLM przypadkowe wycieki ID obszaru i żargonu wywołań narzędzi.

    Strip accidental area ID mentions and internal tool-call jargon from LLM replies.
    """
    cleaned = text.strip()
    if area is not None:
        cleaned = re.sub(
            rf"(?i)\s+o\s+identyfikatorze\s+{area.id}\s*\(\s*{re.escape(area.name)}\s*\)",
            f" {area.name}",
            cleaned,
        )
        cleaned = re.sub(
            rf"(?i)\s+o\s+identyfikatorze\s+{area.id}\b",
            f" {area.name}",
            cleaned,
        )
        cleaned = re.sub(rf"(?i)\s*\(?\barea_id\s*=\s*{area.id}\b\)?", "", cleaned)
    cleaned = re.sub(
        r"(?im)^Wynik\s+funkcji\s+`?(?:search_features|select_by_polygon|count_features|"
        r"summarize_selection|calculate_area)`?[^:\n]*:\s*",
        "",
        cleaned,
    )
    cleaned = re.sub(r"(?im)^Pamiętaj,\s+że\s+ta\s+selekcja\s+nie\s+zawiera[^\n]*\n?", "", cleaned)
    cleaned = re.sub(
        r"\b([Ss])iedli[sś]{1,2}ka\s+firm\s+lub\s+firm\b", r"\1iedziba firmy lub firm", cleaned
    )
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
    return cleaned or text.strip()


def _infer_sort_by_from_question(message_text: str) -> str | None:
    """Wykrywa z pytania użytkownika potrzebę sortowania budynków po liczbie kondygnacji.

    Infer building height sorting mode from user questions about tallest or shortest buildings.
    """
    if _HIGHEST_BUILDING_RE.search(message_text):
        return "levels_desc"
    if _LOWEST_BUILDING_RE.search(message_text):
        return "levels_asc"
    return None


def _strip_thinking_blocks(text: str) -> str:
    """Usuwa bloki <think> oraz wycieki znaczników <tool_call>/<tool_response> z odpowiedzi LLM.

    Remove <think> reasoning blocks and leaked <tool_call>/<tool_response> tags from LLM output.
    """
    cleaned = THINK_BLOCK_RE.sub("", text)
    if "</think>" in cleaned:
        cleaned = cleaned.split("</think>", maxsplit=1)[1]
    cleaned = _TOOL_MARKUP_RE.sub("", cleaned)
    return cleaned.strip()


def build_default_llm_client() -> LLMClient:
    """Tworzy domyślnego klienta LLM na podstawie ustawień Django.

    Create the configured LLM client from Django settings.
    """
    think_val = getattr(settings, "OLLAMA_THINK", None)
    return OllamaClient(
        base_url=getattr(settings, "OLLAMA_BASE_URL", "http://localhost:11434"),
        model=getattr(settings, "OLLAMA_MODEL", "qwen3:1.7b"),
        timeout=float(getattr(settings, "OLLAMA_TIMEOUT", 180.0)),
        think=think_val,
        temperature=0.0,
        num_ctx=int(getattr(settings, "OLLAMA_NUM_CTX", 8192)),
    )


def get_or_create_active_conversation(user: Any, area_id: int | None = None) -> Conversation:
    """Zwraca konwersację użytkownika dla wybranego obszaru lub ogólny wątek roboczy.

    Return the user's conversation for a given area or the general workspace thread.
    """
    if area_id is not None:
        area = UserArea.objects.filter(id=area_id, owner=user).first()
        if area is not None:
            conversation, _ = Conversation.objects.get_or_create(
                owner=user,
                area=area,
                defaults={"title": f"Analiza: {area.name}"},
            )
            return conversation

    conversation = Conversation.objects.filter(owner=user, area__isnull=True).first()
    if conversation is None:
        conversation = Conversation.objects.create(owner=user, title="Rozmowa ogólna")
    return conversation


def _build_capability_prompt(area: UserArea | None, latest_selection_id: int | None = None) -> str:
    """Buduje dedykowany prompt prezentacji możliwości asystenta bez nazw technicznych.

    Build a dedicated capability-presentation prompt without exposing internal tool names.
    """
    area_context = (
        f"Aktualnie wybrany obszar użytkownika: „{area.name}” "
        f"(powierzchnia ok. {round(area.area_m2 / 10_000.0, 2):.2f} ha)."
        if area is not None
        else "Użytkownik nie wybrał jeszcze żadnego obszaru na mapie — przypomnij krótko, "
        "że może narysować poligon lub wybrać obszar z listy po lewej."
    )
    selection_note = (
        f" W rozmowie zapisana jest też ostatnia selekcja (#{latest_selection_id}), "
        "którą można ponownie podsumować."
        if latest_selection_id is not None
        else ""
    )
    return (
        "Jesteś asystentem GIS w aplikacji Geoportal AI. Użytkownik pyta o Twoje "
        "możliwości i dostępne narzędzia.\n"
        "Zaprezentuj po polsku w przejrzystej, przyjaznej formie (z krótkimi przykładami pytań) "
        "5 głównych funkcji opartych na danych BDOT10k i adresach PRG:\n"
        "1. **Selekcja i statystyki zabudowy** — zaznaczenie budynków lub miejsc w wybranym "
        "obszarze na mapie oraz zestawienie ich według typów (np. „Podsumuj typy zabudowy”).\n"
        "2. **Wyszukiwanie obiektów i adresów** — wyszukiwanie budynków oraz punktów POI "
        "(parki, pomniki, stacje, obiekty sportowe) z nazwami, liczbą kondygnacji i adresami "
        "PRG (np. „Czy w tym obszarze znajduje się szkoła lub stadion?”).\n"
        "3. **Zliczanie budynków** — dokładne policzenie obiektów w obszarze lub wybranej "
        "kategorii (np. „Ile budynków mieszkalnych tu stoi?”).\n"
        "4. **Podsumowanie zapisanej selekcji** — szybki powrót do wcześniejszego zaznaczenia "
        "na mapie i jego kategorii.\n"
        "5. **Obliczanie powierzchni obszaru** — dokładny pomiar w m² oraz hektarach w "
        "układzie EPSG:2180 (np. „Jaka jest powierzchnia tego obszaru?”).\n\n"
        "Zasady prezentacji:\n"
        "- NIE podawaj żadnych technicznych nazw funkcji programistycznych ani parametrów "
        "typu area_id.\n"
        "- Podkreśl, że z każdej funkcji korzysta się po prostu wpisując pytanie w tym czacie "
        "(nie wymyślaj nieistniejących przycisków ani opcji menu w interfejsie).\n"
        "- Zakończ krótką zachętą do zadania jednego z przykładowych pytań.\n\n"
        f"{area_context}{selection_note}"
    )


def _build_system_prompt(
    area: UserArea | None,
    latest_selection_id: int | None = None,
    *,
    capability_overview: bool = False,
) -> str:
    """Buduje prompt systemowy zawierający zasady użycia narzędzi MCP i kontekst obszaru.

    Build the system prompt with MCP tool rules and the active area context.
    """
    if capability_overview:
        return _build_capability_prompt(area, latest_selection_id)

    model_name = getattr(settings, "OLLAMA_MODEL", "qwen3:1.7b")
    base_rules = (
        f"Jesteś pomocnym asystentem GIS w Geoportal AI (model {model_name}). "
        "Odpowiadaj naturalnie i zwięźle po polsku wyłącznie na bieżące pytanie.\n"
        "Zasady:\n"
        "- Na powitania, rozmowę ogólną, pytania o siebie/model lub pojęcia GIS (BDOT10k, PRG, "
        "EPSG:2180) odpowiadaj swobodnie bez wywoływania narzędzi.\n"
        "- Przy pytaniach o obiekty, typy zabudowy, liczbę, adresy, kondygnacje lub powierzchnię "
        "obszaru wywołuj narzędzie GIS (jedno najwłaściwsze w turze): search_features dla "
        "konkretnych obiektów/miejsc/adresów (sprawdź też layer_name='places' dla parków, "
        "pomników i stacji), select_by_polygon dla rozkładu wszystkich typów, count_features dla "
        "liczby, calculate_area dla powierzchni.\n"
        "- Nigdy nie zgaduj liczb, nazw, adresów ani powierzchni budynku, których nie ma w wyniku "
        "narzędzia. Nazwy, kategorie i adresy PRG przepisuj dokładnie 1:1; brak nazwy lub adresu "
        "zaznacz wprost.\n"
        "- Nie podawaj użytkownikowi nazw funkcji, parametrów ani numerów ID obszaru."
    )
    if area is not None:
        area_ha = round(area.area_m2 / 10_000.0, 2)
        selection_line = (
            f"- ostatnia selekcja (selection_id): {latest_selection_id}\n"
            if latest_selection_id is not None
            else ""
        )
        return (
            f"{base_rules}\n\n"
            f"Obszar użytkownika: {area.name} ({area.area_m2:.2f} m², {area_ha:.2f} ha)\n"
            f"{selection_line}"
            f"Do wywołań narzędzi używaj area_id={area.id}."
        )
    return (
        f"{base_rules}\n\n"
        "Brak wybranego obszaru — przy pytaniu o konkretny teren poproś o narysowanie lub "
        "wybór obszaru na mapie."
    )


def _is_assistant_error_message(content: str) -> bool:
    """Sprawdza, czy wiadomość asystenta jest komunikatem technicznym o błędzie.

    Return True when an assistant message is a technical error notice.
    """
    return content.startswith(_ASSISTANT_ERROR_PREFIXES)


def _build_history_messages(conversation: Conversation) -> list[dict[str, Any]]:
    """Zwraca ostatnie pary wiadomości user/assistant bez błędów technicznych i prezentacji.

    Return recent user/assistant message pairs omitting technical errors and tool overviews.
    """
    recent = list(
        conversation.messages.filter(
            role__in=[ChatMessage.Role.USER, ChatMessage.Role.ASSISTANT]
        ).order_by("-created_at", "-id")[: MAX_HISTORY_MESSAGES * 2]
    )
    recent.reverse()
    cleaned: list[dict[str, Any]] = []
    pending_user: str | None = None
    for msg in recent:
        if msg.role == ChatMessage.Role.USER:
            pending_user = msg.content
        elif msg.role == ChatMessage.Role.ASSISTANT:
            if _is_assistant_error_message(msg.content) or (
                pending_user is not None and _is_capability_question(pending_user)
            ):
                pending_user = None
                continue
            if pending_user is not None:
                cleaned.append({"role": ChatMessage.Role.USER, "content": pending_user})
                pending_user = None
            cleaned.append({"role": ChatMessage.Role.ASSISTANT, "content": msg.content})
    return cleaned[-MAX_HISTORY_MESSAGES:]


def _get_latest_selection_id(conversation: Conversation) -> int | None:
    """Pobiera identyfikator ostatniej zapisanej selekcji powiązanej z konwersacją.

    Return the latest selection ID linked to the conversation, if any.
    """
    msg = (
        conversation.messages.filter(selection_id__isnull=False)
        .order_by("-created_at", "-id")
        .first()
    )
    return msg.selection_id if msg is not None else None


def _parse_tool_arguments(raw_args: Any) -> dict[str, Any]:
    """Bezpiecznie parsuje argumenty wywołania narzędzia ze słownika lub ciągu JSON.

    Safely parse tool-call arguments from a dict or JSON string.
    """
    if isinstance(raw_args, dict):
        return raw_args
    if isinstance(raw_args, str):
        try:
            parsed = json.loads(raw_args)
            if isinstance(parsed, dict):
                return parsed
        except ValueError:
            return {}
    return {}


def _sanitize_tool_arguments(
    tool_name: str,
    raw_args: dict[str, Any],
    *,
    default_area_id: int | None = None,
) -> dict[str, Any]:
    """Normalizuje typowe aliasy argumentów z LLM i odfiltrowuje nieznane parametry.

    Normalize common LLM argument aliases and strip unknown parameters for MCP.
    """
    args = dict(raw_args)
    if "layer_name" not in args:
        alias_layer = args.pop("layers", args.pop("layer", args.pop("layers_name", None)))
        if isinstance(alias_layer, list) and alias_layer:
            alias_layer = alias_layer[0]
        if isinstance(alias_layer, str) and alias_layer.strip():
            args["layer_name"] = alias_layer.strip()
    if "name_query" not in args:
        alias_query = args.pop("query", args.pop("name", None))
        if isinstance(alias_query, str) and alias_query.strip():
            args["name_query"] = alias_query.strip()
    if "building_type" not in args:
        alias_type = args.pop("type", args.pop("category", None))
        if isinstance(alias_type, str) and alias_type.strip():
            args["building_type"] = alias_type.strip()

    allowed = _TOOL_ALLOWED_KEYS.get(tool_name)
    if allowed is None:
        return args

    cleaned = {k: v for k, v in args.items() if k in allowed and v is not None}
    for text_key in ("name_query", "building_type"):
        raw_val = cleaned.get(text_key)
        if isinstance(raw_val, str):
            norm_val = raw_val.strip().lower()
            if not norm_val or norm_val in _PLACEHOLDER_FILTER_VALUES:
                cleaned.pop(text_key, None)
    if (
        "area_id" in allowed
        and "area_id" not in cleaned
        and "selection_id" not in cleaned
        and default_area_id is not None
    ):
        cleaned["area_id"] = default_area_id
    if tool_name == "search_features" and "limit" in cleaned:
        try:
            cleaned["limit"] = max(1, min(int(cleaned["limit"]), 20))
        except (TypeError, ValueError):
            cleaned.pop("limit", None)
    if tool_name == "search_features" and "sort_by" in cleaned:
        raw_sort = str(cleaned["sort_by"]).strip().lower()
        mapped_sort = _SORT_BY_ALIASES.get(raw_sort)
        if mapped_sort:
            cleaned["sort_by"] = mapped_sort
        else:
            cleaned.pop("sort_by", None)
    return cleaned


def _execute_tool_with_audit(
    *,
    user: Any,
    conversation: Conversation,
    bridge: MCPToolBridge,
    name: str,
    arguments: dict[str, Any],
) -> dict[str, Any]:
    """Wywołuje narzędzie MCP oraz zapisuje czas wykonania, status i ewentualny błąd.

    Invoke an MCP tool and record execution duration, status, and errors.
    """
    started = time.monotonic()
    status = ToolExecutionLog.Status.SUCCESS
    error_message = ""
    try:
        result = bridge.call_tool(user_id=user.id, name=name, arguments=arguments)
        return result
    except Exception as exc:
        status = ToolExecutionLog.Status.ERROR
        error_message = str(exc)
        return {"error": error_message}
    finally:
        duration_ms = max(0, round((time.monotonic() - started) * 1000))
        ToolExecutionLog.objects.create(
            owner=user,
            conversation=conversation,
            tool_name=name[:80],
            arguments_json=arguments,
            status=status,
            duration_ms=duration_ms,
            error_message=error_message,
        )


def record_chat_turn(
    *,
    user: Any,
    message_text: str,
    area_id: int | None = None,
    llm_client: LLMClient | None = None,
    mcp_bridge: MCPToolBridge | None = None,
    agent_model: Any = None,
) -> tuple[Conversation, ChatMessage, ChatMessage]:
    """Zapisuje pytanie użytkownika, uruchamia agenta Pydantic AI <-> MCP i zapisuje odpowiedź.

    Persist user turn, run Pydantic AI GIS agent + MCP tool loop, and persist assistant reply.
    """
    conversation = get_or_create_active_conversation(user, area_id=area_id)
    history = _build_history_messages(conversation)
    prior_selection_id = _get_latest_selection_id(conversation)
    user_msg = ChatMessage.objects.create(
        conversation=conversation,
        role=ChatMessage.Role.USER,
        content=message_text.strip(),
    )

    bridge = mcp_bridge or MCPToolBridge()
    if llm_client is None:
        from chat.agent import run_gis_agent_turn

        reply_text, executed_tools, latest_selection_id = run_gis_agent_turn(
            user=user,
            conversation=conversation,
            message_text=user_msg.content,
            history=history,
            prior_selection_id=prior_selection_id,
            bridge=bridge,
            model=agent_model,
        )
        assistant_msg = ChatMessage.objects.create(
            conversation=conversation,
            selection_id=latest_selection_id,
            role=ChatMessage.Role.ASSISTANT,
            content=reply_text,
            tool_calls_json=executed_tools,
        )
        return conversation, user_msg, assistant_msg

    client = llm_client
    max_rounds = int(getattr(settings, "MAX_TOOL_CALL_ROUNDS", 5))

    is_capability = _is_capability_question(user_msg.content)
    llm_messages: list[dict[str, Any]] = [
        {
            "role": "system",
            "content": _build_system_prompt(
                conversation.area,
                prior_selection_id,
                capability_overview=is_capability,
            ),
        },
        *history,
        {"role": "user", "content": user_msg.content},
    ]

    executed_tools: list[dict[str, Any]] = []
    seen_tool_signatures: set[tuple[str, str]] = set()
    latest_selection_id: int | None = None
    reply_text = ""
    nudged_for_tool = False
    nudged_empty_reply = False

    inferred_sort = _infer_sort_by_from_question(user_msg.content)

    try:
        allow_tools = conversation.area is not None and not is_capability
        tools = bridge.list_tools() if allow_tools else []
        for _ in range(max_rounds):
            raw_response = client.chat_with_tools(messages=llm_messages, tools=tools)
            assistant_payload = raw_response.get("message") or {}
            tool_calls = assistant_payload.get("tool_calls") or []

            if not tool_calls:
                candidate_reply = _strip_thinking_blocks(assistant_payload.get("content") or "")
                needs_tool_check = not executed_tools and _should_enforce_gis_tool(
                    user_msg.content, candidate_reply
                )
                if (
                    tools
                    and not nudged_for_tool
                    and conversation.area is not None
                    and needs_tool_check
                ):
                    nudged_for_tool = True
                    llm_messages.append({"role": "assistant", "content": candidate_reply})
                    llm_messages.append(
                        {
                            "role": "user",
                            "content": (
                                "Nie odpowiadaj z pamięci ani 'Nieznany' przed sprawdzeniem bazy "
                                "GIS. Wywołaj teraz odpowiednie narzędzie (np. search_features lub "
                                f"select_by_polygon dla area_id={conversation.area.id}) przez "
                                "mechanizm tool_calls i opisz wynik."
                            ),
                        }
                    )
                    continue
                if not candidate_reply and executed_tools and not nudged_empty_reply:
                    nudged_empty_reply = True
                    tools = []
                    llm_messages.append(
                        {
                            "role": "user",
                            "content": (
                                "Na podstawie powyższych danych z narzędzia GIS napisz teraz "
                                "krótką i czytelną odpowiedź po polsku dla użytkownika."
                            ),
                        }
                    )
                    continue
                reply_text = candidate_reply
                break

            llm_messages.append(
                {
                    "role": "assistant",
                    "content": assistant_payload.get("content") or "",
                    "tool_calls": tool_calls,
                }
            )

            for call in tool_calls:
                fn = call.get("function") or {}
                tool_name = str(fn.get("name") or "")
                parsed_args = _parse_tool_arguments(fn.get("arguments"))
                tool_args = _sanitize_tool_arguments(
                    tool_name,
                    parsed_args,
                    default_area_id=conversation.area.id if conversation.area is not None else None,
                )
                if inferred_sort is not None:
                    if tool_name == "calculate_area" and any(
                        str((c.get("function") or {}).get("name") or "") == "search_features"
                        for c in tool_calls
                    ):
                        continue
                    if tool_name in {"count_features", "select_by_polygon", "calculate_area"}:
                        tool_name = "search_features"
                        tool_args = {
                            "area_id": (
                                tool_args.get("area_id")
                                if isinstance(tool_args.get("area_id"), int)
                                else (
                                    conversation.area.id if conversation.area is not None else None
                                )
                            ),
                            "sort_by": inferred_sort,
                            "limit": 1,
                        }
                        tool_args = {k: v for k, v in tool_args.items() if v is not None}
                    elif tool_name == "search_features":
                        tool_args.setdefault("sort_by", inferred_sort)
                        tool_args["limit"] = 1

                signature = (tool_name, json.dumps(tool_args, sort_keys=True, ensure_ascii=False))
                if signature in seen_tool_signatures:
                    tools = []
                    llm_payload: dict[str, Any] = {
                        "notice": (
                            "To narzędzie z tymi argumentami było już wywołane w tej turze. "
                            "Odpowiedz teraz użytkownikowi na podstawie wcześniej pobranych danych."
                        )
                    }
                else:
                    seen_tool_signatures.add(signature)
                    tool_result = _execute_tool_with_audit(
                        user=user,
                        conversation=conversation,
                        bridge=bridge,
                        name=tool_name,
                        arguments=tool_args,
                    )
                    if isinstance(tool_result.get("selection_id"), int):
                        latest_selection_id = tool_result["selection_id"]

                    executed_tools.append(
                        {"name": tool_name, "arguments": tool_args, "result": tool_result}
                    )
                    llm_payload = _prepare_tool_payload_for_llm(tool_name, tool_result)
                tool_msg: dict[str, Any] = {
                    "role": "tool",
                    "content": json.dumps(llm_payload, ensure_ascii=False),
                }
                if call.get("id"):
                    tool_msg["tool_call_id"] = call["id"]
                llm_messages.append(tool_msg)
        else:
            reply_text = (
                "Osiągnięto limit wywołań narzędzi GIS w jednej odpowiedzi. "
                "Doprecyzuj pytanie lub spróbuj ponownie."
            )
    except LLMServiceError as exc:
        reply_text = f"Asystent AI jest chwilowo niedostępny: {exc}"
    except Exception as exc:
        reply_text = f"Wystąpił błąd podczas komunikacji z narzędziami GIS: {exc}"

    if not reply_text:
        reply_text = "Nie udało się wygenerować odpowiedzi tekstowej na podstawie wyników."
    elif not _is_assistant_error_message(reply_text):
        reply_text = _sanitize_assistant_reply(reply_text, conversation.area)

    assistant_msg = ChatMessage.objects.create(
        conversation=conversation,
        selection_id=latest_selection_id,
        role=ChatMessage.Role.ASSISTANT,
        content=reply_text,
        tool_calls_json=executed_tools,
    )
    return conversation, user_msg, assistant_msg
