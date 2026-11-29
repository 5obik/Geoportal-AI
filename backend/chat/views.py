from django.contrib.auth.decorators import login_required
from django.http import HttpResponseBadRequest
from django.shortcuts import render
from django.views.decorators.http import require_GET, require_POST
from drf_spectacular.utils import extend_schema
from rest_framework import status, viewsets
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.permissions import IsOwner
from chat.models import Conversation
from chat.serializers import (
    ChatMessageSerializer,
    ChatSendResponseSerializer,
    ChatSendSerializer,
    ConversationSerializer,
)
from chat.services import get_or_create_active_conversation, record_chat_turn

# from django.shortcuts import render

# Create your views here.


def _parse_area_id(raw_value: str | None) -> int | None:
    """Konwertuje opcjonalny identyfikator obszaru z tekstu na liczbę całkowitą lub None.

    Convert an optional string area identifier into an integer or None.
    """
    if not raw_value:
        return None
    try:
        return int(raw_value)
    except ValueError:
        return None


class ConversationViewSet(viewsets.ReadOnlyModelViewSet):
    """Widok API DRF tylko do odczytu dla konwersacji zalogowanego użytkownika.

    Read-only DRF API for authenticated user's chat conversations.
    """

    serializer_class = ConversationSerializer
    permission_classes = [IsAuthenticated, IsOwner]

    def get_queryset(self):
        """Ogranicza listę konwersacji wyłącznie do wątków zalogowanego użytkownika.

        Restrict returned conversations to those owned by the authenticated user.
        """
        if getattr(self, "swagger_fake_view", False):
            return Conversation.objects.none()
        return (
            Conversation.objects.filter(owner=self.request.user)
            .prefetch_related("messages")
            .order_by("-updated_at")
        )


class ChatSendAPIView(APIView):
    """Endpoint DRF przesyłający pytanie w języku naturalnym do asystenta GIS.

    DRF API endpoint for sending natural-language questions to the AI GIS assistant.
    """

    permission_classes = [IsAuthenticated]

    @extend_schema(
        summary="Wysłanie pytania do asystenta GIS",
        request=ChatSendSerializer,
        responses={201: ChatSendResponseSerializer},
    )
    def post(self, request):
        """Przetwarza zapytanie czatu, uruchamia pętlę narzędzi MCP i zwraca odpowiedź.

        Process a chat request, run the MCP tool loop, and return the JSON response.
        """
        serializer = ChatSendSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        conversation, user_msg, assistant_msg = record_chat_turn(
            user=request.user,
            message_text=serializer.validated_data["message"],
            area_id=serializer.validated_data.get("area_id"),
        )
        return Response(
            {
                "conversation_id": conversation.id,
                "user_message": ChatMessageSerializer(user_msg).data,
                "assistant_message": ChatMessageSerializer(assistant_msg).data,
            },
            status=status.HTTP_201_CREATED,
        )


@login_required
@require_POST
def chat_send_partial_view(request):
    """Obsługuje formularz HTMX czatu i zwraca fragment HTML z parą wiadomości.

    Handle HTMX chat form submission and return user + assistant message bubbles.
    """
    message_text = (request.POST.get("message") or "").strip()
    if not message_text:
        return HttpResponseBadRequest("Wiadomość nie może być pusta.")

    area_id = _parse_area_id(request.POST.get("area_id"))
    _, user_msg, assistant_msg = record_chat_turn(
        user=request.user,
        message_text=message_text,
        area_id=area_id,
    )
    return render(
        request,
        "partials/chat_turn.html",
        {
            "messages_pair": [user_msg, assistant_msg],
            "latest_selection_id": assistant_msg.selection_id,
        },
    )


@login_required
@require_GET
def chat_history_partial_view(request):
    """Renderuje pełną historię wiadomości dla wybranego obszaru użytkownika.

    Return full message history HTML partial for the selected user area.
    """
    area_id = _parse_area_id(request.GET.get("area_id"))
    conversation = get_or_create_active_conversation(request.user, area_id=area_id)
    messages = conversation.messages.select_related("selection").all()
    return render(request, "partials/chat_messages.html", {"chat_messages": messages})
