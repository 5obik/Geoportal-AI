from django.apps import AppConfig


class ChatConfig(AppConfig):
    """Konfiguracja aplikacji chat obsługującej orkiestrację czatu AI i MCP.

    Configuration for the chat application orchestrating AI chat and MCP tools.
    """

    default_auto_field = "django.db.models.BigAutoField"
    name = "chat"
