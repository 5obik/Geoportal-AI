"""
URL configuration for config project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/5.2/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""

from django.contrib import admin
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.shortcuts import render
from django.urls import include, path
from drf_spectacular.views import (
    SpectacularAPIView,
    SpectacularRedocView,
    SpectacularSwaggerView,
)


def health_view(request):
    """Zwraca prosty status gotowości aplikacji w formacie JSON.

    Return basic service health status as JSON.
    """
    return JsonResponse({"status": "ok"})


@login_required
def home_view(request):
    """Renderuje główny widok roboczy Geoportal AI z mapą Leaflet i czatem HTMX.

    Render main Geoportal AI workspace with Leaflet map and HTMX chat.
    """
    from chat.services import get_or_create_active_conversation
    from gis.models import UserArea

    areas = UserArea.objects.filter(owner=request.user)
    conversation = get_or_create_active_conversation(request.user)
    messages = conversation.messages.select_related("selection").all()
    return render(
        request,
        "home.html",
        {
            "areas": areas,
            "conversation": conversation,
            "chat_messages": messages,
        },
    )


urlpatterns = [
    path("", home_view, name="home"),
    path("health/", health_view, name="health"),
    path("admin/", admin.site.urls),
    path("accounts/", include("accounts.web_urls")),
    path("gis/", include("gis.web_urls")),
    path("chat/", include("chat.web_urls")),
    path("api/accounts/", include("accounts.urls")),
    path("api/gis/", include("gis.urls")),
    path("api/chat/", include("chat.urls")),
    path("api/schema/", SpectacularAPIView.as_view(), name="schema"),
    path("api/docs/", SpectacularSwaggerView.as_view(url_name="schema"), name="swagger-ui"),
    path("api/redoc/", SpectacularRedocView.as_view(url_name="schema"), name="redoc"),
]
