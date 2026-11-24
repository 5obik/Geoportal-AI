from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from django.contrib.auth import get_user_model
from django.test import RequestFactory

from gis.services import InvalidGeometryError, parse_and_validate_polygon
from gis.views import osm_tile_proxy

VALID_POLYGON = {
    "type": "Polygon",
    "coordinates": [
        [
            [21.00, 52.22],
            [21.02, 52.22],
            [21.02, 52.23],
            [21.00, 52.23],
            [21.00, 52.22],
        ]
    ],
}

UPDATED_POLYGON = {
    "type": "Polygon",
    "coordinates": [
        [
            [21.00, 52.22],
            [21.03, 52.22],
            [21.03, 52.24],
            [21.00, 52.24],
            [21.00, 52.22],
        ]
    ],
}


def test_validate_polygon_accepts_valid_geojson() -> None:
    """Sprawdza akceptację poprawnego poligonu GeoJSON przez walidator.

    Verify that a valid GeoJSON polygon passes validation.
    """
    geom = parse_and_validate_polygon(VALID_POLYGON)
    assert geom.geom_type == "Polygon"
    assert geom.valid


def test_validate_polygon_rejects_point() -> None:
    """Sprawdza odrzucenie geometrii Point przez walidator poligonu.

    Verify that Point geometries are rejected by the polygon validator.
    """
    with pytest.raises(InvalidGeometryError, match="Polygon"):
        parse_and_validate_polygon({"type": "Point", "coordinates": [21.0, 52.2]})


def test_validate_polygon_rejects_self_intersection() -> None:
    """Sprawdza odrzucenie samoprzecinającego się poligonu przez walidator.

    Verify that self-intersecting polygons are rejected by topology validation.
    """
    bowtie = {
        "type": "Polygon",
        "coordinates": [
            [
                [21.0, 52.2],
                [21.02, 52.22],
                [21.02, 52.2],
                [21.0, 52.22],
                [21.0, 52.2],
            ]
        ],
    }
    with pytest.raises(InvalidGeometryError, match="topologicznie"):
        parse_and_validate_polygon(bowtie)


def test_validate_polygon_rejects_oversized_area() -> None:
    """Sprawdza odrzucenie poligonu przekraczającego maksymalny limit powierzchni.

    Verify that polygons exceeding the area limit are rejected.
    """
    huge = {
        "type": "Polygon",
        "coordinates": [
            [
                [19.0, 51.0],
                [21.0, 51.0],
                [21.0, 53.0],
                [19.0, 53.0],
                [19.0, 51.0],
            ]
        ],
    }
    with pytest.raises(InvalidGeometryError, match="limit"):
        parse_and_validate_polygon(huge)


def test_workspace_and_api_require_authentication(client, api_client) -> None:
    """Sprawdza przekierowania i kody HTTP 401 dla niezalogowanych żądań.

    Verify redirects and 401 responses for unauthenticated web and API requests.
    """
    assert client.get("/").status_code == 302
    assert client.get("/accounts/login/").status_code == 200
    assert client.get("/accounts/register/").status_code == 200
    assert client.get("/gis/tiles/12/2287/1346.png").status_code == 302
    assert api_client.get("/api/gis/areas/").status_code == 401


def test_osm_tile_proxy_validates_coords_and_falls_back() -> None:
    """Sprawdza walidację współrzędnych kafelka oraz fallback dostawcy OSM/CARTO.

    Verify tile coordinate validation and OSM to CARTO fallback in the tile proxy.
    """
    rf = RequestFactory()
    req = rf.get("/gis/tiles/99/0/0.png")
    req.user = SimpleNamespace(is_authenticated=True)
    assert osm_tile_proxy(req, z=99, x=0, y=0).status_code == 400

    blocked_resp = MagicMock(status_code=403, content=b"")
    ok_resp = MagicMock(status_code=200, content=b"PNGDATA", headers={"content-type": "image/png"})
    req_ok = rf.get("/gis/tiles/12/2287/1346.png")
    req_ok.user = SimpleNamespace(is_authenticated=True)

    with patch("gis.views.httpx.get", side_effect=[blocked_resp, ok_resp]) as mocked_get:
        resp = osm_tile_proxy(req_ok, z=12, x=2287, y=1346)
    assert resp.status_code == 200
    assert resp.content == b"PNGDATA"
    assert mocked_get.call_count == 2


@pytest.mark.integration
def test_user_area_crud_and_owner_isolation(api_client, user) -> None:
    """Testuje pełny CRUD obszarów oraz izolację dostępu między użytkownikami.

    Test full UserArea CRUD operations and cross-user access isolation.
    """
    other_user = get_user_model().objects.create_user(
        username="other_user",
        password="other-password-123",
    )

    api_client.force_authenticate(user=user)
    create_resp = api_client.post(
        "/api/gis/areas/",
        {"name": "Mokotów", "geometry": VALID_POLYGON},
        format="json",
    )
    assert create_resp.status_code == 201
    area_id = create_resp.data["id"]
    assert create_resp.data["area_m2"] > 0

    patch_resp = api_client.patch(
        f"/api/gis/areas/{area_id}/",
        {"name": "Mokotów v2", "geometry": UPDATED_POLYGON},
        format="json",
    )
    assert patch_resp.status_code == 200
    assert patch_resp.data["name"] == "Mokotów v2"
    assert patch_resp.data["area_m2"] > create_resp.data["area_m2"]

    api_client.force_authenticate(user=other_user)
    assert api_client.get(f"/api/gis/areas/{area_id}/").status_code == 404
    assert api_client.patch(f"/api/gis/areas/{area_id}/", {"name": "Hack"}).status_code == 404
    assert api_client.delete(f"/api/gis/areas/{area_id}/").status_code == 404

    api_client.force_authenticate(user=user)
    assert api_client.delete(f"/api/gis/areas/{area_id}/").status_code == 204


@pytest.mark.integration
def test_workspace_html_and_chat_partials(client, user) -> None:
    """Testuje renderowanie mapy na stronie głównej oraz fragmentów HTMX czatu.

    Test main workspace HTML rendering and HTMX chat partial responses.
    """
    client.force_login(user)

    home_resp = client.get("/")
    assert home_resp.status_code == 200
    content = home_resp.content.decode("utf-8")
    assert "leaflet" in content.lower()
    assert "Asystent GIS" in content
    assert "Co potrafi Asystent GIS?" in content
    assert "Jakie masz narzędzia?" in content

    from pydantic_ai.messages import ModelResponse, TextPart
    from pydantic_ai.models.function import FunctionModel

    fake_model = FunctionModel(
        lambda messages, info: ModelResponse(parts=[TextPart("**Wybierz obszar** na mapie.")])
    )
    with patch("chat.agent.build_default_pydantic_model", return_value=fake_model):
        chat_resp = client.post("/chat/partials/send/", {"message": "Ile budynków?"})
    assert chat_resp.status_code == 200
    body = chat_resp.content.decode("utf-8")
    assert "Ile budynków?" in body
    assert "<strong>Wybierz obszar</strong> na mapie." in body
