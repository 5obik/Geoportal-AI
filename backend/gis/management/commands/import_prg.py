import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from django.contrib.gis.gdal import CoordTransform, DataSource, OGRGeometry, SpatialReference
from django.contrib.gis.geos import GEOSGeometry, Point
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

from gis.bdot_helpers import to_ewkb_hex
from gis.models import AddressPoint, Building

DEFAULT_SHP_PATH = "data/PRG_PunktyAdresowe_1465.shp"
SRID_PUWG92 = 2180
SRID_WGS84 = 4326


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


def _to_wgs84_point_ewkb_hex(
    ogr_geom: OGRGeometry,
    coord_transform: CoordTransform | None = None,
) -> str:
    """Transformuje geometrię punktową OGR do formatu EWKB hex w układzie WGS84.

    Transform an OGR Point geometry to WGS84 EWKB hex.
    """
    geom = ogr_geom.clone()
    if coord_transform is not None:
        geom.transform(coord_transform)
    geos = GEOSGeometry(geom.wkb, srid=SRID_WGS84)
    if not isinstance(geos, Point):
        raise ValueError(f"Oczekiwano geometrii Point, otrzymano: {geos.geom_type}")
    return to_ewkb_hex(geos.wkb, srid=SRID_WGS84)


def _clean_str(raw: Any, max_len: int) -> str:
    """Normalizuje wartość tekstową z pliku Shapefile i przycina ją do maksymalnej długości.

    Normalize a Shapefile string attribute and truncate it to the column limit.
    """
    if raw is None:
        return ""
    return str(raw).strip()[:max_len]


def _build_prg_row(
    feat: Any,
    ewkb_hex: str,
    imported_at: datetime,
) -> tuple[Any, ...]:
    """Mapuje pojedynczy punkt adresowy PRG na wiersz COPY tabeli gis_address_point.

    Map one PRG address feature to a gis_address_point COPY row.
    """
    return (
        _clean_str(feat.get("ID_IIP"), 128),
        _clean_str(feat.get("NAZWA_ULC"), 120),
        _clean_str(feat.get("NUMER_PORZ"), 32),
        _clean_str(feat.get("KOD_POCZT"), 16),
        _clean_str(feat.get("NAZWA_MSC"), 80),
        _clean_str(feat.get("NAZWA_GMI"), 80),
        _clean_str(feat.get("TERYT_GMI"), 16),
        _clean_str(feat.get("ID_ULIC"), 16),
        _clean_str(feat.get("ID_SIMC"), 16),
        _clean_str(feat.get("DATA_NAD"), 20),
        ewkb_hex,
        imported_at,
    )


def link_addresses_to_buildings() -> tuple[int, int]:
    """Przypisuje punkty adresowe PRG do budynków BDOT10k (zawieranie lub odległość <= 5 m).

    Match PRG address points to BDOT10k buildings (containment, then <= 5m nearest).
    """
    addr_table = AddressPoint._meta.db_table
    bldg_table = Building._meta.db_table
    with connection.cursor() as cursor:
        cursor.execute(
            f"""
            UPDATE {addr_table} ap
            SET building_id = matched.building_id
            FROM (
                SELECT DISTINCT ON (ap2.id) ap2.id AS ap_id, b.id AS building_id
                FROM {addr_table} ap2
                JOIN {bldg_table} b ON ST_Intersects(b.geom, ap2.geom)
                WHERE ap2.building_id IS NULL
                ORDER BY ap2.id, b.id
            ) AS matched
            WHERE ap.id = matched.ap_id;
            """
        )
        inside_count = cursor.rowcount

        # Prefilter in geometry degrees (~9m) to hit the GIST index before exact 5m geography check.
        cursor.execute(
            f"""
            UPDATE {addr_table} ap
            SET building_id = matched.building_id
            FROM (
                SELECT DISTINCT ON (ap2.id) ap2.id AS ap_id, b.id AS building_id
                FROM {addr_table} ap2
                JOIN {bldg_table} b
                  ON ST_DWithin(b.geom, ap2.geom, 0.00008)
                 AND ST_DWithin(b.geom::geography, ap2.geom::geography, 5.0)
                WHERE ap2.building_id IS NULL
                ORDER BY ap2.id, ST_Distance(b.geom::geography, ap2.geom::geography), b.id
            ) AS matched
            WHERE ap.id = matched.ap_id;
            """
        )
        nearby_count = cursor.rowcount
    return inside_count, nearby_count


class Command(BaseCommand):
    """Polecenie Django importujące punkty adresowe PRG (.shp) i łączące je z budynkami.

    Import PRG address points from Shapefile (.shp) and link them to BDOT10k buildings.
    """

    help = "Importuje punkty adresowe PRG (.shp) do PostGIS i wiąże je z budynkami BDOT10k."

    def add_arguments(self, parser) -> None:
        """Definiuje argumenty wiersza poleceń dla importu punktów adresowych PRG.

        Register CLI arguments for the PRG address import command.
        """
        parser.add_argument(
            "shp_path",
            nargs="?",
            default=DEFAULT_SHP_PATH,
            help=f"Ścieżka do pliku .shp (domyślnie {DEFAULT_SHP_PATH}).",
        )
        parser.add_argument(
            "--truncate",
            action="store_true",
            help="Wyczyść tabelę gis_address_point przed importem.",
        )
        parser.add_argument(
            "--limit",
            type=int,
            default=0,
            help="Maksymalna liczba punktów do zaimportowania (0 = bez limitu).",
        )
        parser.add_argument(
            "--bbox",
            type=str,
            default="",
            help="Opcjonalny filtr obszaru: min_lon,min_lat,max_lon,max_lat (WGS84).",
        )
        parser.add_argument(
            "--skip-link",
            action="store_true",
            help="Pomiń przestrzenne wiązanie punktów adresowych z budynkami.",
        )

    def handle(self, *args, **options) -> None:
        """Wczytuje punkty adresowe PRG przez PostgreSQL COPY i wiąże je przestrzennie z budynkami.

        Load PRG address points via PostgreSQL COPY and spatially link them to buildings.
        """
        if connection.vendor != "postgresql":
            raise CommandError(
                "Polecenie import_prg wymaga PostgreSQL/PostGIS (ustaw USE_POSTGIS=true)."
            )

        shp_path = Path(options["shp_path"])
        if not shp_path.exists():
            raise CommandError(f"Nie znaleziono pliku: {shp_path}")

        ds = DataSource(str(shp_path))
        addr_layer = ds[0]

        layer_srs = addr_layer.srs
        if layer_srs is None or layer_srs.srid is None:
            source_srs = SpatialReference(SRID_PUWG92)
        else:
            source_srs = layer_srs
        wgs84_srs = SpatialReference(SRID_WGS84)
        coord_transform = (
            CoordTransform(source_srs, wgs84_srs) if source_srs.srid != SRID_WGS84 else None
        )

        if options["bbox"]:
            filter_geom = _parse_bbox(options["bbox"])
            if source_srs.srid != SRID_WGS84:
                filter_geom.transform(CoordTransform(wgs84_srs, source_srs))
            addr_layer.spatial_filter = filter_geom

        if options["truncate"]:
            self.stdout.write("Czyszczenie tabeli gis_address_point...")
            with connection.cursor() as cursor:
                cursor.execute(
                    f"TRUNCATE TABLE {AddressPoint._meta.db_table} RESTART IDENTITY CASCADE;"
                )

        start = time.monotonic()
        imported_at = datetime.now(tz=UTC)
        limit: int = max(0, options["limit"])
        imported_count = 0
        skipped_invalid = 0

        self.stdout.write(f"Rozpoczynam import punktów adresowych PRG z {shp_path}...")

        copy_sql = (
            f"COPY {AddressPoint._meta.db_table} "
            "(id_iip, ulica, numer, kod_pocztowy, miejscowosc, gmina, "
            "teryt_gmi, id_ulic, id_simc, data_nad, geom, imported_at) FROM STDIN"
        )
        with transaction.atomic():
            with (
                connection.cursor() as dj_cursor,
                dj_cursor.cursor.copy(copy_sql) as copy_stream,
            ):
                for feat in addr_layer:
                    if limit and imported_count >= limit:
                        break
                    try:
                        ewkb_hex = _to_wgs84_point_ewkb_hex(feat.geom, coord_transform)
                        row = _build_prg_row(feat, ewkb_hex, imported_at)
                    except (TypeError, ValueError, RuntimeError):
                        skipped_invalid += 1
                        continue
                    copy_stream.write_row(row)
                    imported_count += 1
                    if imported_count % 50_000 == 0:
                        elapsed = time.monotonic() - start
                        self.stdout.write(
                            f"  Zaimportowano {imported_count:,} punktów ({elapsed:.1f}s)..."
                        )

            inside_linked = 0
            nearby_linked = 0
            if not options["skip_link"]:
                self.stdout.write("Wiązanie punktów adresowych PRG z budynkami BDOT10k...")
                inside_linked, nearby_linked = link_addresses_to_buildings()

        elapsed = time.monotonic() - start
        self.stdout.write(
            self.style.SUCCESS(
                f"Import PRG zakończony w {elapsed:.1f}s: punkty={imported_count:,}, "
                f"powiązane_w_obrysie={inside_linked:,}, powiązane_do_5m={nearby_linked:,}, "
                f"pominięte={skipped_invalid:,}."
            )
        )
