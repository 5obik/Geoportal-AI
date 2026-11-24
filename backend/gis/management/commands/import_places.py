import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from django.contrib.gis.gdal import CoordTransform, DataSource, SpatialReference
from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction

from gis.bdot_helpers import (
    BDOT_BASE_COPY_COLUMNS,
    clean_name,
    extract_bdot_base_values,
    safe_feat_get,
    to_ewkb_hex,
)
from gis.models import Place

DEFAULT_BDOT_DIR = "data/BDOT"
SRID_WGS84 = 4326
PLACE_COPY_COLUMNS: tuple[str, ...] = (
    *BDOT_BASE_COPY_COLUMNS,
    "source_layer",
    "category",
    "rodzaj",
    "name",
    "geom",
)

# (filename, layer_name, semantic_category)
PLACE_LAYER_SPECS: tuple[tuple[str, str, str], ...] = (
    ("PL.PZGiK.330.BDOT10k.1465__OT_OIKM_P.gpkg", "OT_OIKM_P", "komunikacja"),
    ("PL.PZGiK.330.BDOT10k.1465__OT_OIOR_P.gpkg", "OT_OIOR_P", "obiekty_specjalne"),
    ("PL.PZGiK.330.BDOT10k.1465__OT_KUSK_A.gpkg", "OT_KUSK_A", "rekreacja_i_zielen"),
    ("PL.PZGiK.330.BDOT10k.1465__OT_KUZA_A.gpkg", "OT_KUZA_A", "dziedzictwo"),
)


def _build_place_row(
    feat: Any,
    *,
    source_layer: str,
    category: str,
    ewkb_hex: str,
    imported_at: datetime,
) -> tuple[Any, ...]:
    """Mapuje obiekt POI/kompleksu BDOT10k na wiersz COPY tabeli gis_place.

    Map one BDOT10k POI/complex feature into a gis_place COPY row.
    """
    raw_name = safe_feat_get(feat, "NAZWA")
    raw_extra = safe_feat_get(feat, "INFORMACJADODATKOWA")
    resolved_name = clean_name(raw_name, max_len=255) or clean_name(raw_extra, max_len=255)
    return (
        *extract_bdot_base_values(feat, imported_at),
        source_layer[:20],
        category[:40],
        str(safe_feat_get(feat, "RODZAJ") or "").strip()[:100],
        resolved_name,
        ewkb_hex,
    )


class Command(BaseCommand):
    """Polecenie Django importujące warstwy miejsc BDOT10k (OT_OIKM_P, OT_OIOR_P, OT_KUSK_A,
    OT_KUZA_A).

    Import BDOT10k place & POI layers (OT_OIKM_P, OT_OIOR_P, OT_KUSK_A, OT_KUZA_A).
    """

    help = "Importuje wybrane warstwy miejsc i POI BDOT10k z data/BDOT do PostGIS."

    def add_arguments(self, parser) -> None:
        """Definiuje argumenty wiersza poleceń dla importu warstw miejsc BDOT10k.

        Register CLI arguments for the BDOT10k places import command.
        """
        parser.add_argument(
            "--dir",
            default=DEFAULT_BDOT_DIR,
            help=f"Katalog z plikami .gpkg BDOT10k (domyślnie {DEFAULT_BDOT_DIR}).",
        )
        parser.add_argument(
            "--truncate",
            action="store_true",
            help="Wyczyść tabelę gis_place przed importem.",
        )

    def handle(self, *args, **options) -> None:
        """Importuje wybrane warstwy miejsc i POI z katalogu data/BDOT przez PostgreSQL COPY.

        Import selected BDOT10k place and POI layers into PostGIS via COPY.
        """
        if connection.vendor != "postgresql":
            raise CommandError(
                "Polecenie import_places wymaga PostgreSQL/PostGIS (ustaw USE_POSTGIS=true)."
            )

        bdot_dir = Path(options["dir"])
        if not bdot_dir.exists():
            raise CommandError(f"Nie znaleziono katalogu: {bdot_dir}")

        if options["truncate"]:
            self.stdout.write("Czyszczenie tabeli gis_place...")
            with connection.cursor() as cursor:
                cursor.execute(f"TRUNCATE TABLE {Place._meta.db_table} RESTART IDENTITY CASCADE;")

        start = time.monotonic()
        imported_at = datetime.now(tz=UTC)
        total_count = 0
        skipped_invalid = 0
        wgs84_srs = SpatialReference(SRID_WGS84)

        copy_sql = f"COPY {Place._meta.db_table} ({', '.join(PLACE_COPY_COLUMNS)}) FROM STDIN"

        with (
            transaction.atomic(),
            connection.cursor() as dj_cursor,
            dj_cursor.cursor.copy(copy_sql) as copy_stream,
        ):
            for filename, layer_name, category in PLACE_LAYER_SPECS:
                gpkg_path = bdot_dir / filename
                if not gpkg_path.exists():
                    self.stdout.write(f"Pominięto brakujący plik: {gpkg_path}")
                    continue

                ds = DataSource(str(gpkg_path))
                if layer_name not in [layer.name for layer in ds]:
                    continue

                layer = ds[layer_name]
                coord_transform = (
                    CoordTransform(layer.srs, wgs84_srs)
                    if layer.srs is not None and layer.srs.srid != SRID_WGS84
                    else None
                )
                layer_count = 0
                for feat in layer:
                    try:
                        geom = feat.geom.clone()
                        if coord_transform is not None:
                            geom.transform(coord_transform)
                        ewkb_hex = to_ewkb_hex(geom.wkb, srid=SRID_WGS84)
                        row = _build_place_row(
                            feat,
                            source_layer=layer_name,
                            category=category,
                            ewkb_hex=ewkb_hex,
                            imported_at=imported_at,
                        )
                    except (TypeError, ValueError, RuntimeError):
                        skipped_invalid += 1
                        continue
                    copy_stream.write_row(row)
                    layer_count += 1
                    total_count += 1
                self.stdout.write(f"  {layer_name} ({category}): zaimportowano {layer_count:,}")

        elapsed = time.monotonic() - start
        self.stdout.write(
            self.style.SUCCESS(
                f"Import miejsc BDOT10k zakończony w {elapsed:.1f}s: "
                f"razem={total_count:,}, pominięte={skipped_invalid:,}."
            )
        )
