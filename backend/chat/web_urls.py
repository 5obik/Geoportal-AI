from django.urls import path

from chat.views import chat_history_partial_view, chat_send_partial_view

app_name = "chat_web"

urlpatterns = [
    path("partials/send/", chat_send_partial_view, name="chat-send-partial"),
    path("partials/history/", chat_history_partial_view, name="chat-history-partial"),
]
