import httpx
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse, HttpResponseBadRequest
from django.shortcuts import render
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from accounts.permissions import IsOwner
from gis.models import AnalysisSelection, UserArea
from gis.serializers import AnalysisSelectionSerializer, UserAreaSerializer
from gis.services import get_selection_geojson

OSM_TILE_USER_AGENT = (
    "Geoportal-AI/0.1 (AIPER1 GIS project; +https://github.com/5obik/Geoportal-AI)"
)
TILE_PROVIDERS = (
    (
        "https://tile.openstreetmap.org/{z}/{x}/{y}.png",
        {"User-Agent": OSM_TILE_USER_AGENT},
    ),
    (
        "https://a.basemaps.cartocdn.com/rastertiles/voyager/{z}/{x}/{y}.png",
        {"User-Agent": OSM_TILE_USER_AGENT},
    ),
)

# from django.shortcuts import render

# Create your views here.


class UserAreaViewSet(viewsets.ModelViewSet):
    """API CRUD DRF dla poligonów zapisanych przez uwierzytelnionego użytkownika.

    REST CRUD API for authenticated user's saved polygons.
    """

    serializer_class = UserAreaSerializer
    permission_classes = [IsAuthenticated, IsOwner]

    def get_queryset(self):
        """Ogranicza zwracane obszary wyłącznie do rekordów zalogowanego użytkownika.

        Restrict returned areas to those owned by the authenticated user.
        """
        if getattr(self, "swagger_fake_view", False):
            return UserArea.objects.none()
        return UserArea.objects.filter(owner=self.request.user)


class AnalysisSelectionViewSet(viewsets.ReadOnlyModelViewSet):
    """API DRF tylko do odczytu dla selekcji przestrzennych użytkownika i ich GeoJSON.

    Read-only API for user's spatial selections and their GeoJSON features.
    """

    serializer_class = AnalysisSelectionSerializer
    permission_classes = [IsAuthenticated, IsOwner]

    def get_queryset(self):
        """Ogranicza zwracane selekcje wyłącznie do rekordów zalogowanego użytkownika.

        Restrict returned selections to those owned by the authenticated user.
        """
        if getattr(self, "swagger_fake_view", False):
            return AnalysisSelection.objects.none()
        return AnalysisSelection.objects.filter(owner=self.request.user)

    @extend_schema(
        summary="GeoJSON FeatureCollection wybranej selekcji",
        responses={200: OpenApiTypes.OBJECT},
    )
    @action(detail=True, methods=["get"])
    def geojson(self, request, pk=None):
        """Zwraca FeatureCollection GeoJSON dla wskazanej selekcji użytkownika.

        Return GeoJSON FeatureCollection payload for the specified user selection.
        """
        selection = self.get_object()
        payload = get_selection_geojson(user_id=request.user.id, selection_id=selection.id)
        return Response(payload)


@login_required
def areas_partial_view(request):
    """Renderuje listę zapisanych obszarów użytkownika jako fragment HTMX.

    Render saved user areas list as an HTMX partial.
    """
    areas = UserArea.objects.filter(owner=request.user)
    return render(request, "partials/areas_list.html", {"areas": areas})


@login_required
def osm_tile_proxy(request, z: int, x: int, y: int):
    """Pośredniczy w pobieraniu kafelków OpenStreetMap z nagłówkiem User-Agent i fallbackiem CARTO.

    Proxy OpenStreetMap tiles with a compliant User-Agent and CARTO fallback.
    """
    if not (0 <= z <= 19):
        return HttpResponseBadRequest("Nieprawidłowy poziom zoom.")
    max_coord = 1 << z
    if not (0 <= x < max_coord and 0 <= y < max_coord):
        return HttpResponseBadRequest("Nieprawidłowe współrzędne kafelka.")

    for url_template, headers in TILE_PROVIDERS:
        url = url_template.format(z=z, x=x, y=y)
        try:
            upstream = httpx.get(url, headers=headers, timeout=5.0)
            if upstream.status_code == 200 and upstream.content:
                response = HttpResponse(
                    upstream.content,
                    content_type=upstream.headers.get("content-type", "image/png"),
                )
                response["Cache-Control"] = "public, max-age=86400"
                return response
        except httpx.HTTPError:
            continue

    return HttpResponse(status=502)
