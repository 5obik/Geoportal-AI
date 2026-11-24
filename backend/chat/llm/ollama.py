from typing import Any

import httpx

from chat.llm.base import LLMServiceError


class OllamaClient:
    """Adapter HTTP dla lokalnego serwera Ollama obsługującego wywoływanie narzędzi.

    HTTP adapter for local Ollama inference with tool-calling support.
    """

    def __init__(
        self,
        base_url: str,
        model: str,
        *,
        timeout: float = 60.0,
        think: bool | str | None = None,
        temperature: float = 0.0,
        num_ctx: int | None = 4096,
    ) -> None:
        """Inicjalizuje klienta HTTP Ollama z parametrami modelu, limitu czasu i kontekstu.

        Initialize the Ollama HTTP client with model, timeout, and context parameters.
        """
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout
        self.think = think
        self.temperature = temperature
        self.num_ctx = num_ctx

    def chat_with_tools(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Wysyła wiadomości oraz definicje narzędzi do endpointu /api/chat w Ollama.

        Send conversation messages and tool definitions to Ollama's /api/chat endpoint.
        """
        options: dict[str, Any] = {"temperature": self.temperature}
        if self.num_ctx is not None:
            options["num_ctx"] = self.num_ctx
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "tools": tools,
            "stream": False,
            "options": options,
        }
        if self.think is not None:
            payload["think"] = self.think
        try:
            with httpx.Client(timeout=self.timeout) as client:
                response = client.post(f"{self.base_url}/api/chat", json=payload)
                response.raise_for_status()
                data = response.json()
        except httpx.TimeoutException as exc:
            raise LLMServiceError(
                f"Przekroczono limit czasu ({self.timeout:.0f}s) odpowiedzi z Ollama."
            ) from exc
        except httpx.HTTPStatusError as exc:
            detail = exc.response.text[:200]
            raise LLMServiceError(
                f"Błąd serwera Ollama ({exc.response.status_code}): {detail}"
            ) from exc
        except (httpx.HTTPError, ValueError) as exc:
            raise LLMServiceError(
                f"Nie udało się połączyć z serwerem Ollama ({self.base_url}). "
                "Upewnij się, że działa."
            ) from exc

        if not isinstance(data, dict) or "message" not in data:
            raise LLMServiceError("Nieprawidłowy format odpowiedzi z Ollama.")
        return data
