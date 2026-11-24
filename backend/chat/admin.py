from django.contrib import admin

from chat.models import ChatMessage, Conversation, ToolExecutionLog

# Register your models here.


@admin.register(Conversation)
class ConversationAdmin(admin.ModelAdmin):
    """Konfiguracja panelu administracyjnego dla konwersacji czatu AI.

    Django admin configuration for AI chat conversations.
    """

    list_display = ("id", "owner", "area", "title", "updated_at")
    search_fields = ("title", "owner__username")


@admin.register(ChatMessage)
class ChatMessageAdmin(admin.ModelAdmin):
    """Konfiguracja panelu administracyjnego dla wiadomości czatu.

    Django admin configuration for chat messages.
    """

    list_display = ("id", "conversation", "role", "selection", "created_at")
    list_filter = ("role",)


@admin.register(ToolExecutionLog)
class ToolExecutionLogAdmin(admin.ModelAdmin):
    """Konfiguracja panelu administracyjnego dla logów wywołań narzędzi MCP.

    Django admin configuration for MCP tool execution audit logs.
    """

    list_display = ("id", "owner", "tool_name", "status", "duration_ms", "created_at")
    list_filter = ("status", "tool_name")
