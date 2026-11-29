from rest_framework import serializers

from chat.models import ChatMessage, Conversation


class ChatMessageSerializer(serializers.ModelSerializer):
    """Serializator pojedynczej wiadomości w historii konwersacji.

    Serializer for individual messages within a conversation.
    """

    class Meta:
        model = ChatMessage
        fields = ("id", "role", "content", "selection", "tool_calls_json", "created_at")
        read_only_fields = fields


class ConversationSerializer(serializers.ModelSerializer):
    """Serializator tylko do odczytu dla konwersacji użytkownika i historii wiadomości.

    Read-only serializer for user conversations and message history.
    """

    messages = ChatMessageSerializer(many=True, read_only=True)

    class Meta:
        model = Conversation
        fields = ("id", "area", "title", "created_at", "updated_at", "messages")
        read_only_fields = fields


class ChatSendSerializer(serializers.Serializer):
    """Serializator danych wejściowych przy wysyłaniu wiadomości do asystenta GIS.

    Input serializer for sending a message to the AI GIS assistant.
    """

    message = serializers.CharField(max_length=4000, trim_whitespace=True)
    area_id = serializers.IntegerField(required=False, allow_null=True)


class ChatSendResponseSerializer(serializers.Serializer):
    """Serializator odpowiedzi REST API po przetworzeniu tury czatu z asystentem GIS.

    Response serializer returned after processing an AI GIS assistant chat turn.
    """

    conversation_id = serializers.IntegerField()
    user_message = ChatMessageSerializer()
    assistant_message = ChatMessageSerializer()
