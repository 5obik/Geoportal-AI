import asyncio
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.contrib.gis.geos import MultiPolygon, Point, Polygon
from django.db import connections
from fastmcp import Client
from fastmcp.exceptions import ToolError

from gis.models import AddressPoint, Building, Place, UserArea
from gis.services import calculate_area_m2
from mcp_server.server import mcp, resolve_trusted_user_id, trusted_user_context

EXPECTED_TOOLS = {
    "select_by_polygon",
    "search_features",
    "count_features",
    "summarize_selection",
    "calculate_area",
}


def test_mcp_exposes_expected_tools_without_user_id_param() -> None:
    """Sprawdza listę narzędzi MCP, brak parametru user_id oraz zasób gis://layers.

    Verify exposed MCP tool names, absence of user_id params, and gis://layers resource.
    """

    """Sprawdza udostępniane narzędzia MCP, brak parametru user_id i zasób gis://layers."""

    async def _check() -> None:
        """Wywołuje list_tools i list_resources na serwerze FastMCP.

        Query list_tools and list_resources on the FastMCP server.
        """
        async with Client(mcp) as client:
            tools = await client.list_tools()
            names = {tool.name for tool in tools}
            assert names == EXPECTED_TOOLS
            for tool in tools:
                props = tool.input_schema.get("properties", {})
                assert "user_id" not in props
                assert "owner_id" not in props

            resources = await client.list_resources()
            assert any(str(res.uri) == "gis://layers" for res in resources)

    asyncio.run(_check())


def test_resolve_trusted_user_id_rejects_missing_or_invalid_headers(monkeypatch) -> None:
    """Weryfikuje odrzucanie brakujących lub błędnych nagłówków X-MCP-Internal-Token i X-User-Id.

    Verify rejection of missing or invalid X-MCP-Internal-Token and X-User-Id headers.
    """
    monkeypatch.setenv("MCP_INTERNAL_TOKEN", "secret-token")

    with (
        patch("mcp_server.server.get_http_headers", return_value={}),
        pytest.raises(PermissionError),
    ):
        resolve_trusted_user_id()

    with (
        patch(
            "mcp_server.server.get_http_headers",
            return_value={"x-mcp-internal-token": "wrong", "x-user-id": "1"},
        ),
        pytest.raises(PermissionError),
    ):
        resolve_trusted_user_id()

    with (
        patch(
            "mcp_server.server.get_http_headers",
            return_value={"x-mcp-internal-token": "secret-token", "x-user-id": "abc"},
        ),
        pytest.raises(PermissionError),
    ):
        resolve_trusted_user_id()

    with patch(
        "mcp_server.server.get_http_headers",
        return_value={"x-mcp-internal-token": "secret-token", "x-user-id": "42"},
    ):
        assert resolve_trusted_user_id() == 42


def test_mcp_tool_rejects_unauthenticated_call() -> None:
    """Sprawdza odmowę wykonania narzędzia MCP bez zaufanego kontekstu użytkownika.

    Verify MCP tool calls fail when trusted user context headers are missing.
    """

    """Sprawdza odmowę wykonania narzędzia MCP bez zaufanego kontekstu użytkownika."""

    async def _call() -> None:
        """Wywołuje narzędzie calculate_area bez nagłówka X-User-Id.

        Call calculate_area without an X-User-Id header.
        """
        async with Client(mcp) as client:
            with (
                patch("mcp_server.server.get_http_headers", return_value={}),
                pytest.raises(ToolError),
            ):
                await client.call_tool("calculate_area", {"area_id": 1})

    asyncio.run(_call())


def test_mcp_select_by_polygon_unit_with_mocked_service() -> None:
    """Testuje kontrakt narzędzia select_by_polygon przy zamockowanym serwisie GIS.

    Test select_by_polygon MCP contract using a mocked GIS domain service.
    """
    mock_result = {
        "selection_id": 7,
        "area_id": 3,
        "layer_name": "buildings",
        "total_count": 15,
        "categories": {"residential": 12, "school": 3},
        "truncated": False,
    }

    async def _call() -> None:
        """Uruchamia select_by_polygon z kontekstem zaufanego użytkownika.

        Invoke select_by_polygon within a trusted_user_context.
        """
        async with Client(mcp) as client:
            with (
                trusted_user_context(99),
                patch(
                    "mcp_server.server.gis_services.select_buildings_by_polygon",
                    return_value=mock_result,
                ) as mocked,
            ):
                result = await client.call_tool(
                    "select_by_polygon",
                    {"area_id": 3, "building_type": "residential"},
                )
                assert result.data.selection_id == 7
                assert result.data.total_count == 15
                mocked.assert_called_once_with(
                    user_id=99,
                    area_id=3,
                    layer_name="buildings",
                    building_type="residential",
                    name_query=None,
                )

    asyncio.run(_call())


@pytest.mark.integration
def test_mcp_tools_postgis_spatial_queries_and_user_isolation(transactional_db, api_client) -> None:
    """Testuje zapytania przestrzenne MCP na PostGIS, wyszukiwanie oraz izolację użytkowników.

    Test MCP spatial queries on PostGIS, feature search, and user isolation.
    """
    user_model = get_user_model()
    user = user_model.objects.create_user(
        username="mcp_owner",
        password="owner-password-123",
    )
    other_user = user_model.objects.create_user(
        username="mcp_other",
        password="other-password-123",
    )

    area_poly = Polygon.from_bbox((21.00, 52.22, 21.02, 52.24))
    area_poly.srid = 4326
    area = UserArea.objects.create(
        owner=user,
        name="Śródmieście test",
        geom=area_poly,
        area_m2=calculate_area_m2(area_poly),
    )

    inside_b1 = Polygon.from_bbox((21.005, 52.225, 21.006, 52.226))
    inside_b2 = Polygon.from_bbox((21.010, 52.230, 21.011, 52.231))
    outside_b3 = Polygon.from_bbox((21.050, 52.250, 21.051, 52.251))

    Building.objects.create(
        lokalny_id="bdot-1001",
        idegib="146501_1_BUD",
        name="Kamienica A",
        funkcja_ogolna="budynki mieszkalne",
        building_type="budynek wielorodzinny",
        geom=MultiPolygon(inside_b1, srid=4326),
    )
    b2 = Building.objects.create(
        lokalny_id="bdot-1002",
        idegib="146501_2_BUD",
        name="Szkoła B",
        informacja_dodatkowa="PGE Narodowy",
        funkcja_ogolna="budynki oświaty, nauki i kultury oraz budynki sportowe",
        building_type="hala sportowa",
        funkcja_szczegolowa="hala sportowa|obiekt handlowo-usługowy",
        kod_kst="107",
        levels=3,
        geom=MultiPolygon(inside_b2, srid=4326),
    )
    Place.objects.create(
        source_layer="OT_OIKM_P",
        category="komunikacja",
        lokalny_id="oikm-1",
        rodzaj="wejście do stacji metra",
        name="Metro Centrum",
        geom=Point(21.0102, 52.2302, srid=4326),
    )
    AddressPoint.objects.create(
        id_iip="prg-1002",
        ulica="ulica Krakowskie Przedmieście",
        numer="26/28",
        kod_pocztowy="00-927",
        miejscowosc="Warszawa",
        building=b2,
        geom=Point(21.0105, 52.2305, srid=4326),
    )
    Building.objects.create(
        lokalny_id="bdot-1003",
        idegib="146501_3_BUD",
        name="Poza obszarem",
        funkcja_ogolna="budynki mieszkalne",
        building_type="budynek jednorodzinny",
        geom=MultiPolygon(outside_b3, srid=4326),
    )

    async def _run_owner_flow() -> int:
        """Wykonuje pełną sekwencję wywołań narzędzi MCP jako właściciel obszaru.

        Execute the full sequence of MCP tool calls as the area owner.
        """
        try:
            async with Client(mcp) as client:
                with trusted_user_context(user.id):
                    sel = await client.call_tool("select_by_polygon", {"area_id": area.id})
                    assert sel.data.total_count == 2
                    assert sel.data.categories == {"budynek wielorodzinny": 1, "hala sportowa": 1}
                    selection_id = sel.data.selection_id

                    summary = await client.call_tool(
                        "summarize_selection", {"selection_id": selection_id}
                    )
                    assert summary.data.total_count == 2

                    counted = await client.call_tool(
                        "count_features",
                        {"area_id": area.id, "building_type": "hala sportowa"},
                    )
                    assert counted.data.total_count == 1

                    # Tolerancja literówki i wyszukiwanie po informacja_dodatkowa
                    typo_sport = await client.call_tool(
                        "search_features",
                        {"area_id": area.id, "building_type": "sporotwy"},
                    )
                    assert typo_sport.data.total_count == 1
                    assert typo_sport.data.matched_samples[0].informacja_dodatkowa == "PGE Narodowy"

                    stadion_search = await client.call_tool(
                        "search_features",
                        {"area_id": area.id, "name_query": "Stadion Narodowy"},
                    )
                    assert stadion_search.data.total_count == 1
                    assert (
                        stadion_search.data.matched_samples[0].informacja_dodatkowa
                        == "PGE Narodowy"
                    )

                    # Ogólne wyszukiwanie stawia obiekty publiczne przed blokami
                    ranked = await client.call_tool(
                        "search_features",
                        {"area_id": area.id, "limit": 2},
                    )
                    assert ranked.data.matched_samples[0].lokalny_id == "bdot-1002"

                    alias_counted = await client.call_tool(
                        "count_features",
                        {"area_id": area.id, "building_type": "bloki"},
                    )
                    assert alias_counted.data.total_count == 1

                    # Sklep w budynku wielofunkcyjnym (funkcja_szczegolowa)
                    fsbud_counted = await client.call_tool(
                        "count_features",
                        {"area_id": area.id, "building_type": "sklep"},
                    )
                    assert fsbud_counted.data.total_count == 1

                    places_searched = await client.call_tool(
                        "search_features",
                        {"area_id": area.id, "layer_name": "places"},
                    )
                    assert places_searched.data.total_count == 1
                    assert places_searched.data.matched_samples[0].name == "Metro Centrum"
                    assert (
                        places_searched.data.matched_samples[0].building_type
                        == "wejście do stacji metra"
                    )

                    searched = await client.call_tool(
                        "search_features",
                        {"area_id": area.id, "name_query": "Szkoła"},
                    )
                    assert searched.data.total_count == 1
                    assert searched.data.categories == {"hala sportowa": 1}
                    assert searched.data.matched_samples[0].lokalny_id == "bdot-1002"
                    assert searched.data.matched_samples[0].idegib == "146501_2_BUD"
                    assert searched.data.matched_samples[0].levels == 3
                    assert searched.data.matched_samples[0].addresses == [
                        "ulica Krakowskie Przedmieście 26/28, 00-927 Warszawa"
                    ]

                    tallest = await client.call_tool(
                        "search_features",
                        {"area_id": area.id, "sort_by": "levels_desc"},
                    )
                    levels_list = [
                        item.levels
                        for item in tallest.data.matched_samples
                        if item.levels is not None
                    ]
                    assert levels_list == sorted(levels_list, reverse=True)

                    metrics = await client.call_tool("calculate_area", {"area_id": area.id})
                    assert metrics.data.area_m2 > 0
                    assert metrics.data.area_ha > 0

                    return selection_id
        finally:
            connections.close_all()

    selection_id = asyncio.run(_run_owner_flow())

    async def _run_other_user_blocked() -> None:
        """Weryfikuje odrzucenie dostępu innego użytkownika do cudzego obszaru i selekcji.

        Verify another user is blocked from accessing foreign areas or selections.
        """
        try:
            async with Client(mcp) as client:
                with trusted_user_context(other_user.id):
                    with pytest.raises(ToolError):
                        await client.call_tool("select_by_polygon", {"area_id": area.id})
                    with pytest.raises(ToolError):
                        await client.call_tool(
                            "summarize_selection", {"selection_id": selection_id}
                        )
        finally:
            connections.close_all()

    asyncio.run(_run_other_user_blocked())

    api_client.force_authenticate(user=user)
    geojson_resp = api_client.get(f"/api/gis/selections/{selection_id}/geojson/")
    assert geojson_resp.status_code == 200
    assert geojson_resp.data["type"] == "FeatureCollection"
    assert len(geojson_resp.data["features"]) == 2

    api_client.force_authenticate(user=other_user)
    assert api_client.get(f"/api/gis/selections/{selection_id}/geojson/").status_code == 404
