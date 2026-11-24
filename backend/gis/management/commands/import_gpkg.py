import json
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from django.contrib.gis.gdal import CoordTransform, DataSource, OGRGeometry, SpatialReference
from django.contrib.gis.geos import GEOSGeometry, MultiPolygon, Polygon
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

from gis.bdot_helpers import (
    BDOT_BASE_COPY_COLUMNS,
    clean_name,
    extract_bdot_base_values,
    parse_smallint,
    safe_feat_get,
    to_ewkb_hex,
)
from gis.models import Building

BDOT_BUILDINGS_LAYER = "OT_BUBD_A"
DEFAULT_GPKG_PATH = "data/BDOT/PL.PZGiK.330.BDOT10k.1465__OT_BUBD_A.gpkg"
SRID_WGS84 = 4326
BUILDING_COPY_COLUMNS: tuple[str, ...] = (
    *BDOT_BASE_COPY_COLUMNS,
    "idegib",
    "kod_kst",
    "funkcja_ogolna",
    "building_type",
    "funkcja_szczegolowa",
    "name",
    "levels",
    "tags",
    "geom",
)


def _parse_bbox(raw_bbox: str) -> OGRGeometry:
    """Parsuje parametr --bbox (WGS84) do geometrii prostokąta OGR Polygon.

    Parse the --bbox WGS84 bounding-box string into an OGR Polygon geometry.
    """
    parts = [p.strip() for p in raw_bbox.split(",")]
    if len(parts) != 4:
        raise CommandError("Parametr --bbox musi mieć format: min_lon,min_lat,max_lon,max_lat")
    try:
        min_lon, min_lat, max_lon, max_lat = (float(p) for p in parts)
    except ValueError as exc:
        raise CommandError("Nieprawidłowe współrzędne w --bbox.") from exc
    wkt = (
        f"POLYGON(({min_lon} {min_lat}, {max_lon} {min_lat}, "
        f"{max_lon} {max_lat}, {min_lon} {max_lat}, {min_lon} {min_lat}))"
    )
    return OGRGeometry(wkt, srs=SRID_WGS84)


def _to_wgs84_multipolygon_ewkb_hex(
    ogr_geom: OGRGeometry,
    coord_transform: CoordTransform | None = None,
) -> str:
    """Transformuje poligon/multipoligon OGR do MultiPolygon EWKB hex w układzie WGS84.

    Transform an OGR polygon/multipolygon to WGS84 MultiPolygon EWKB hex.
    """
    geom = ogr_geom.clone()
    if coord_transform is not None:
        geom.transform(coord_transform)
    geos = GEOSGeometry(geom.wkb, srid=SRID_WGS84)
    if isinstance(geos, Polygon):
        geos = MultiPolygon(geos, srid=SRID_WGS84)
    elif not isinstance(geos, MultiPolygon):
        raise ValueError(f"Nieobsługiwany typ geometrii: {geos.geom_type}")
    return to_ewkb_hex(geos.wkb, srid=SRID_WGS84)


def _build_bdot_row(
    feat: Any,
    ewkb_hex: str,
    imported_at: datetime,
) -> tuple[Any, ...]:
    """Mapuje pojedynczy budynek BDOT10k (OT_BUBD_A) na wiersz COPY tabeli gis_building.

    Map one BDOT10k OT_BUBD_A feature to a gis_building COPY row.
    """
    raw_general = str(safe_feat_get(feat, "FUNKCJAOGOLNABUDYNKU") or "").strip()
    raw_specific = str(
        safe_feat_get(feat, "PRZEWAZAJACAFUNKCJABUDYNKU")
        or safe_feat_get(feat, "FSBUD")
        or raw_general
    ).strip()
    raw_fsbud = str(safe_feat_get(feat, "FSBUD") or raw_specific).strip()
    raw_levels = safe_feat_get(feat, "LICZBAKONDYGNACJI")
    levels = parse_smallint(str(raw_levels)) if raw_levels is not None else None
    return (
        *extract_bdot_base_values(feat, imported_at),
        str(safe_feat_get(feat, "IDEGIB") or "").strip()[:64],
        str(safe_feat_get(feat, "KODKST") or "").strip()[:16],
        raw_general[:100],
        raw_specific[:100],
        raw_fsbud[:255],
        clean_name(safe_feat_get(feat, "NAZWA")),
        levels,
        json.dumps({}, ensure_ascii=False),
        ewkb_hex,
    )


class Command(BaseCommand):
    """Polecenie Django importujące budynki BDOT10k (OT_BUBD_A) z pliku .gpkg do PostGIS.

    Import BDOT10k OT_BUBD_A buildings from a GeoPackage (.gpkg) into PostGIS.
    """

    help = "Importuje budynki BDOT10k (OT_BUBD_A) z pliku GeoPackage (.gpkg) do PostGIS."

    def add_arguments(self, parser) -> None:
        """Definiuje argumenty wiersza poleceń dla importu budynków BDOT10k.

        Register CLI arguments for the BDOT10k building import command.
        """
        parser.add_argument(
            "gpkg_path",
            nargs="?",
            default=DEFAULT_GPKG_PATH,
            help=f"Ścieżka do pliku .gpkg (domyślnie {DEFAULT_GPKG_PATH}).",
        )
        parser.add_argument(
            "--truncate",
            action="store_true",
            help="Wyczyść tabelę gis_building przed importem.",
        )
        parser.add_argument(
            "--limit",
            type=int,
            default=0,
            help="Maksymalna liczba budynków do zaimportowania (0 = bez limitu).",
        )
        parser.add_argument(
            "--bbox",
            type=str,
            default="",
            help="Opcjonalny filtr obszaru: min_lon,min_lat,max_lon,max_lat (WGS84).",
        )

    def handle(self, *args, **options) -> None:
        """Wczytuje warstwę OT_BUBD_A z pliku .gpkg i zapisuje budynki przez PostgreSQL COPY.

        Load OT_BUBD_A features from a GeoPackage and stream them via PostgreSQL COPY.
        """
        if connection.vendor != "postgresql":
            raise CommandError(
                "Polecenie import_gpkg wymaga PostgreSQL/PostGIS (ustaw USE_POSTGIS=true)."
            )

        gpkg_path = Path(options["gpkg_path"])
        if not gpkg_path.exists():
            raise CommandError(f"Nie znaleziono pliku: {gpkg_path}")

        ds = DataSource(str(gpkg_path))
        if BDOT_BUILDINGS_LAYER not in [layer.name for layer in ds]:
            raise CommandError(f"Brak warstwy BDOT10k '{BDOT_BUILDINGS_LAYER}' w {gpkg_path}.")

        spatial_filter = _parse_bbox(options["bbox"]) if options["bbox"] else None

        if options["truncate"]:
            self.stdout.write("Czyszczenie tabeli gis_building...")
            with connection.cursor() as cursor:
                cursor.execute(
                    f"TRUNCATE TABLE {Building._meta.db_table} RESTART IDENTITY CASCADE;"
                )

        start = time.monotonic()
        imported_at = datetime.now(tz=UTC)
        limit: int = max(0, options["limit"])
        buildings_count = 0
        skipped_invalid = 0

        self.stdout.write(f"Rozpoczynam import BDOT10k z {gpkg_path}...")

        buildings_layer = ds[BDOT_BUILDINGS_LAYER]
        layer_srs = buildings_layer.srs
        wgs84_srs = SpatialReference(SRID_WGS84)
        coord_transform: CoordTransform | None = None
        if layer_srs is not None and layer_srs.srid != SRID_WGS84:
            coord_transform = CoordTransform(layer_srs, wgs84_srs)

        if spatial_filter is not None:
            filter_geom = spatial_filter.clone()
            if layer_srs is not None and layer_srs.srid != SRID_WGS84:
                filter_geom.transform(CoordTransform(wgs84_srs, layer_srs))
            buildings_layer.spatial_filter = filter_geom

        building_sql = (
            f"COPY {Building._meta.db_table} ({', '.join(BUILDING_COPY_COLUMNS)}) FROM STDIN"
        )
        with (
            transaction.atomic(),
            connection.cursor() as dj_cursor,
            dj_cursor.cursor.copy(building_sql) as building_copy,
        ):
            for feat in buildings_layer:
                if limit and buildings_count >= limit:
                    break
                try:
                    ewkb_hex = _to_wgs84_multipolygon_ewkb_hex(feat.geom, coord_transform)
                    row = _build_bdot_row(feat, ewkb_hex, imported_at)
                except (TypeError, ValueError, RuntimeError):
                    skipped_invalid += 1
                    continue
                building_copy.write_row(row)
                buildings_count += 1
                if buildings_count % 50_000 == 0:
                    elapsed = time.monotonic() - start
                    self.stdout.write(
                        f"  Zaimportowano {buildings_count:,} budynków ({elapsed:.1f}s)..."
                    )

        elapsed = time.monotonic() - start
        self.stdout.write(
            self.style.SUCCESS(
                f"Import BDOT10k zakończony w {elapsed:.1f}s: "
                f"budynki={buildings_count:,}, pominięte={skipped_invalid:,}."
            )
        )
