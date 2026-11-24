from django.conf import settings
from django.db import models

# Create your models here.


class Conversation(models.Model):
    """Wątek rozmowy użytkownika z asystentem AI powiązany opcjonalnie z obszarem.

    User conversation thread with the AI assistant optionally scoped to an area.
    """

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="conversations",
    )
    area = models.ForeignKey(
        "geodata.UserArea",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="conversations",
    )
    title = models.CharField(max_length=200, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "chat_conversation"
        ordering = ["-updated_at"]

    def __str__(self) -> str:
        """Zwraca tytuł konwersacji lub jej czytelny identyfikator.

        Return the conversation title or a readable identifier.
        """
        return self.title or f"Conversation #{self.pk}"


class ChatMessage(models.Model):
    """Pojedyncza wiadomość w konwersacji użytkownika z asystentem.

    Single message within a user-assistant conversation.
    """

    class Role(models.TextChoices):
        """Dopuszczalne role nadawcy wiadomości w konwersacji.

        Allowed message sender roles within a conversation.
        """

        USER = "user", "User"
        ASSISTANT = "assistant", "Assistant"
        TOOL = "tool", "Tool"

    conversation = models.ForeignKey(
        Conversation,
        on_delete=models.CASCADE,
        related_name="messages",
    )
    selection = models.ForeignKey(
        "geodata.AnalysisSelection",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="chat_messages",
    )
    role = models.CharField(max_length=20, choices=Role.choices)
    content = models.TextField(blank=True, default="")
    tool_calls_json = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "chat_message"
        ordering = ["created_at", "id"]
        indexes = [
            models.Index(fields=["conversation", "created_at"]),
        ]

    def __str__(self) -> str:
        """Zwraca skrócony opis roli nadawcy oraz identyfikator wiadomości.

        Return a concise representation of the message role and primary key.
        """
        return f"[{self.role}] #{self.pk}"


class ToolExecutionLog(models.Model):
    """Rekord audytu wywołań narzędzi MCP rejestrujący czas, status i błędy.

    Audit log record for MCP tool calls storing duration, status, and errors.
    """

    class Status(models.TextChoices):
        """Możliwe statusy zakończenia pojedynczego wywołania narzędzia MCP.

        Possible execution outcome statuses for an MCP tool invocation.
        """

        SUCCESS = "success", "Success"
        ERROR = "error", "Error"
        TIMEOUT = "timeout", "Timeout"

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="tool_execution_logs",
    )
    conversation = models.ForeignKey(
        Conversation,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="tool_logs",
    )
    tool_name = models.CharField(max_length=80)
    arguments_json = models.JSONField(default=dict, blank=True)
    status = models.CharField(max_length=20, choices=Status.choices)
    duration_ms = models.PositiveIntegerField(default=0)
    error_message = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "chat_tool_execution_log"
        ordering = ["-created_at"]
