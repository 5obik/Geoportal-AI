from typing import Any, Protocol


class LLMServiceError(RuntimeError):
    """Wyjątek zgłaszany przy niedostępności lub błędzie skonfigurowanego backendu LLM.

    Raised when the configured LLM backend is unavailable or returns an error.
    """


class LLMClient(Protocol):
    """Abstrakcyjny interfejs adaptera inferencji LLM (Ollama, vLLM itp.).

    Abstract interface for LLM inference backends (Ollama, vLLM, etc.).
    """

    def chat_with_tools(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Wysyła historię wiadomości i schematy narzędzi do modelu i zwraca odpowiedź.

        Send chat messages and tool schemas to the model and return the response.
        """
        ...
