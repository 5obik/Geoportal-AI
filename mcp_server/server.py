import os
import sys
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

import django
from django.apps import apps
from django.conf import settings as django_settings
from fastmcp import FastMCP
from fastmcp.server.dependencies import get_http_headers

from mcp_server.schemas import (
    AreaCalculationResult,
    FeatureCountResult,
    FeatureSearchResult,
    SelectionSummary,
)


def ensure_django_setup() -> None:
    """Inicjalizuje ORM Django podczas uruchamiania serwera MCP jako osobnego procesu.

    Initialize Django ORM when running the MCP server as a standalone process.
    """
    if apps.ready:
        return
    backend_dir = Path(__file__).resolve().parent.parent / "backend"
    if str(backend_dir) not in sys.path:
        sys.path.insert(0, str(backend_dir))
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    django.setup()


ensure_django_setup()

from django.db import close_old_connections  # noqa: E402

from gis import services as gis_services  # noqa: E402

_trusted_user_id_ctx: ContextVar[int | None] = ContextVar("trusted_user_id", default=None)

mcp = FastMCP("geoportal-gis")


@contextmanager
def trusted_user_context(user_id: int):
    """Wiąże zaufany identyfikator użytkownika w obrębie procesu (dla orkiestratora i testów).

    Bind a trusted user ID in-process (for orchestrator calls and tests).
    """
    token = _trusted_user_id_ctx.set(user_id)
    try:
        yield
    finally:
        _trusted_user_id_ctx.reset(token)


def resolve_trusted_user_id() -> int:
    """Ustala ID zalogowanego użytkownika wyłącznie z kontekstu serwera lub nagłówków HTTP.

    Resolve authenticated user ID exclusively from trusted server context or HTTP headers.
    """
    ctx_user_id = _trusted_user_id_ctx.get()
    if ctx_user_id is not None:
        return ctx_user_id

    headers = {k.lower(): v for k, v in get_http_headers(include_all=True).items()}
    raw_expected = os.getenv("MCP_INTERNAL_TOKEN")
    if raw_expected is None:
        raw_expected = getattr(django_settings, "MCP_INTERNAL_TOKEN", "")
    expected_token = raw_expected.strip()
    if expected_token:
        provided_token = headers.get("x-mcp-internal-token", "")
        if provided_token != expected_token:
            raise PermissionError("Brak poprawnego tokenu wewnętrznego MCP.")

    raw_user_id = headers.get("x-user-id", "").strip()
    if not raw_user_id:
        raise PermissionError("Brak zaufanego kontekstu użytkownika (X-User-Id).")
    try:
        user_id = int(raw_user_id)
    except ValueError as exc:
        raise PermissionError("Nieprawidłowy identyfikator użytkownika w nagłówku.") from exc
    if user_id <= 0:
        raise PermissionError("Identyfikator użytkownika musi być dodatni.")
    return user_id


@contextmanager
def _mcp_context():
    """Zarządza połączeniami Django DB w wątku i rozwiązuje zaufany kontekst użytkownika.

    Ensure clean Django DB connections per thread and resolve trusted user ID.
    """
    close_old_connections()
    try:
        yield resolve_trusted_user_id()
    finally:
        close_old_connections()


@mcp.tool()
def select_by_polygon(
    area_id: int,
    layer_name: str = "buildings",
    building_type: str | None = None,
    name_query: str | None = None,
) -> SelectionSummary:
    """
    Zlicza i grupuje obiekty ('buildings' lub 'places') przecinające wybrany obszar użytkownika oraz
    zapisuje selekcję do statystyk kategorii.
    """
    with _mcp_context() as user_id:
        result = gis_services.select_buildings_by_polygon(
            user_id=user_id,
            area_id=area_id,
            layer_name=layer_name,
            building_type=building_type,
            name_query=name_query,
        )
    return SelectionSummary(**result)


@mcp.tool()
def search_features(
    area_id: int,
    layer_name: str = "buildings",
    building_type: str | None = None,
    name_query: str | None = None,
    sort_by: str | None = None,
    limit: int = 10,
) -> FeatureSearchResult:
    """
    Wyszukuje konkretne budynki lub miejsca BDOT10k ('buildings' lub 'places') według nazwy, typu
    lub funkcji wraz z liczbą kondygnacji i adresami PRG. Ustaw sort_by='levels_desc' przy pytaniach
    o najwyższe budynki (najwięcej kondygnacji) lub 'levels_asc' dla najniższych.
    """
    with _mcp_context() as user_id:
        result = gis_services.search_buildings(
            user_id=user_id,
            area_id=area_id,
            layer_name=layer_name,
            building_type=building_type,
            name_query=name_query,
            sort_by=sort_by,
            limit=limit,
        )
    return FeatureSearchResult(**result)


@mcp.tool()
def count_features(
    area_id: int | None = None,
    selection_id: int | None = None,
    building_type: str | None = None,
) -> FeatureCountResult:
    """Zlicza budynki w wybranym obszarze użytkownika lub w zapisanej wcześniej selekcji."""
    with _mcp_context() as user_id:
        result = gis_services.count_buildings(
            user_id=user_id,
            area_id=area_id,
            selection_id=selection_id,
            building_type=building_type,
        )
    return FeatureCountResult(**result)


@mcp.tool()
def summarize_selection(selection_id: int) -> SelectionSummary:
    """Zwraca łączną liczbę obiektów oraz rozkład kategorii dla zapisanej selekcji."""
    with _mcp_context() as user_id:
        result = gis_services.summarize_selection_for_user(
            user_id=user_id,
            selection_id=selection_id,
        )
    return SelectionSummary(**result)


@mcp.tool()
def calculate_area(area_id: int) -> AreaCalculationResult:
    """
    Oblicza powierzchnię zapisanego obszaru użytkownika w metrach kwadratowych i hektarach w
    układzie metrycznym EPSG:2180.
    """
    with _mcp_context() as user_id:
        result = gis_services.calculate_user_area_metrics(
            user_id=user_id,
            area_id=area_id,
        )
    return AreaCalculationResult(**result)


@mcp.resource("gis://layers")
def list_available_layers() -> dict[str, dict[str, object]]:
    """Opisuje dostępne warstwy GIS oraz dozwolone filtry udostępniane przez serwer MCP."""
    return {
        "buildings": {
            "description": (
                "Obrysy budynków BDOT10k (OT_BUBD_A: funkcje szczegółowe, kondygnacje, "
                "KŚT, stan) z adresami PRG (EPSG:4326)"
            ),
            "allowed_filters": ["building_type", "name_query"],
            "metric_crs": "EPSG:2180",
        },
        "places": {
            "description": (
                "Miejsca i POI BDOT10k (OT_OIKM_P komunikacja/metro, OT_OIOR_P pomniki/fontanny, "
                "OT_KUSK_A parki/sport, OT_KUZA_A zespoły historyczne i muzea)"
            ),
            "allowed_filters": ["building_type", "name_query"],
            "metric_crs": "EPSG:2180",
        },
    }


def main() -> None:
    """Uruchamia serwer FastMCP z użyciem skonfigurowanego transportu Streamable HTTP.

    Run the FastMCP server over Streamable HTTP.
    """
    host = os.getenv("MCP_SERVER_HOST", "0.0.0.0")
    port = int(os.getenv("MCP_SERVER_PORT", "8001"))
    transport = os.getenv("MCP_TRANSPORT", "streamable-http")
    mcp.run(transport=transport, host=host, port=port)


if __name__ == "__main__":
    main()
