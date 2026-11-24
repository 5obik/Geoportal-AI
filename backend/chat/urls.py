from django.urls import path
from rest_framework.routers import DefaultRouter

from chat.views import ChatSendAPIView, ConversationViewSet

app_name = "chat"

router = DefaultRouter()
router.register("conversations", ConversationViewSet, basename="conversation")

urlpatterns: list = [
    path("send/", ChatSendAPIView.as_view(), name="send"),
    *router.urls,
]
