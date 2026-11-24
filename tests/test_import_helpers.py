from datetime import UTC, datetime

import pytest
from django.contrib.gis.gdal import CoordTransform, OGRGeometry, SpatialReference
from django.contrib.gis.geos import GEOSGeometry

from gis.bdot_helpers import (
    clean_name,
    format_address,
    parse_bdot_datetime,
    parse_smallint,
    to_ewkb_hex,
)
from gis.management.commands.import_gpkg import (
    BUILDING_COPY_COLUMNS,
    _build_bdot_row,
    _to_wgs84_multipolygon_ewkb_hex,
)
from gis.management.commands.import_places import PLACE_COPY_COLUMNS, _build_place_row
from gis.management.commands.import_prg import _build_prg_row, _to_wgs84_point_ewkb_hex
from gis.models import AdminArea, Building, OTObiektTopograficzny, Place


def test_to_ewkb_hex_embeds_srid_4326() -> None:
    """Sprawdza osadzenie identyfikatora SRID 4326 w formacie EWKB hex.

    Verify that SRID 4326 is embedded cleanly in EWKB hex output.
    """
    point = GEOSGeometry("POINT (21.0122 52.2297)")
    ewkb_hex = to_ewkb_hex(point.wkb, srid=4326)
    restored = GEOSGeometry(ewkb_hex)
    assert restored.srid == 4326
    assert restored.geom_type == "Point"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("  Pałac Kultury  ", "Pałac Kultury"),
        ("fixme", ""),
        ("NONE", ""),
        (None, ""),
    ],
)
def test_clean_name(raw: str | None, expected: str) -> None:
    """Sprawdza czyszczenie pustych i zastępczych nazw obiektów BDOT10k.

    Verify cleaning whitespace and placeholder names in BDOT10k attributes.
    """
    assert clean_name(raw) == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("4", 4),
        ("12.6 m", 13),
        ("999999", None),
        ("brak", None),
    ],
)
def test_parse_smallint(raw: str | None, expected: int | None) -> None:
    """Sprawdza parsowanie liczby kondygnacji w zakresie PostgreSQL SMALLINT.

    Verify integer parsing and PostgreSQL SMALLINT clamping.
    """
    assert parse_smallint(raw) == expected


def test_bdot_polygon_transforms_2180_to_4326_multipolygon_and_maps_fields() -> None:
    """Sprawdza transformację geometrii 2180->4326 oraz mapowanie pól budynku BDOT10k.

    Verify EPSG:2180 to 4326 MultiPolygon transform and BDOT10k building row mapping.
    """
    poly_2180 = OGRGeometry(
        "POLYGON ((637000 486000, 637020 486000, 637020 486020, 637000 486020, 637000 486000))",
        srs=2180,
    )
    ct = CoordTransform(SpatialReference(2180), SpatialReference(4326))
    ewkb_hex = _to_wgs84_multipolygon_ewkb_hex(poly_2180, ct)
    geom = GEOSGeometry(ewkb_hex)
    assert geom.srid == 4326
    assert geom.geom_type == "MultiPolygon"
    minx, miny, maxx, maxy = geom.extent
    assert 20.5 < minx < maxx < 21.5
    assert 52.0 < miny < maxy < 52.5

    class FakeFeature:
        """Lekka atrapa obiektu OGR Feature dla budynku BDOT10k.

        Lightweight mock OGR Feature representing a BDOT10k building.
        """

        fid = 42
        _data = {
            "TERYT": "1465",
            "LOKALNYID": "ABC-123",
            "PRZESTRZENNAZW": "PL.PZGiK.330.BDOT10k",
            "WERSJA": "2025-06-01T12:00:00.000",
            "POCZATEKWERSJIOBIEKTU": "2025-06-01T12:00:00.000",
            "OZNACZENIEZMIANY": "W/UMWM-UU/UM/CG/5189/2024",
            "SKROTKARTOGRAFICZNY": "szk.",
            "UWAGI": "brak uwag",
            "IDEGIB": "146514_8.0001_BUD",
            "FUNKCJAOGOLNABUDYNKU": "budynki oświaty, nauki i kultury oraz budynki sportowe",
            "PRZEWAZAJACAFUNKCJABUDYNKU": "szkoła wyższa",
            "KODKST": "107",
            "KODKARTO10K": "0010_320_1",
            "KATEGORIAISTNIENIA": "eksploatowany",
            "ZRODLODANYCHGEOMETRYCZNYCH": "EGiB",
            "LICZBAKONDYGNACJI": 4.0,
            "NAZWA": "Auditorium Maximum",
            "INFORMACJADODATKOWA": "Wydział Nauk Politycznych UW",
            "FSBUD": "szkoła wyższa|obiekt handlowo-usługowy",
        }

        def get(self, key: str):
            """Zwraca wartość wskazanego atrybutu testowego.

            Return the value of the requested test attribute.
            """
            return self._data.get(key)

    row = _build_bdot_row(FakeFeature(), ewkb_hex, datetime(2026, 1, 1, tzinfo=UTC))
    mapped = dict(zip(BUILDING_COPY_COLUMNS, row, strict=True))
    assert mapped["lokalny_id"] == "ABC-123"
    assert mapped["przestrzen_nazw"] == "PL.PZGiK.330.BDOT10k"
    assert mapped["wersja"] == datetime(2025, 6, 1, 12, 0, tzinfo=UTC)
    assert mapped["oznaczenie_zmiany"] == "W/UMWM-UU/UM/CG/5189/2024"
    assert mapped["skrot_kartograficzny"] == "szk."
    assert mapped["uwagi"] == "brak uwag"
    assert mapped["idegib"] == "146514_8.0001_BUD"
    assert mapped["teryt"] == "1465"
    assert mapped["kod_kst"] == "107"
    assert mapped["kod_karto10k"] == "0010_320_1"
    assert mapped["funkcja_ogolna"] == "budynki oświaty, nauki i kultury oraz budynki sportowe"
    assert mapped["building_type"] == "szkoła wyższa"
    assert mapped["funkcja_szczegolowa"] == "szkoła wyższa|obiekt handlowo-usługowy"
    assert mapped["name"] == "Auditorium Maximum"
    assert mapped["informacja_dodatkowa"] == "Wydział Nauk Politycznych UW"
    assert mapped["levels"] == 4
    assert mapped["kategoria_istnienia"] == "eksploatowany"
    assert mapped["zrodlo_danych"] == "EGiB"


def test_place_row_mapping() -> None:
    """Sprawdza mapowanie pól warstwy miejsc BDOT10k wraz z fallbackiem nazwy.

    Verify BDOT10k place row mapping including INFORMACJADODATKOWA name fallback.
    """

    """Sprawdza mapowanie pól warstwy miejsc BDOT10k wraz z fallbackiem nazwy."""

    class FakePlaceFeature:
        """Lekka atrapa obiektu OGR Feature dla miejsca BDOT10k.

        Lightweight mock OGR Feature representing a BDOT10k place.
        """

        fields = [
            "LOKALNYID",
            "PRZESTRZENNAZW",
            "WERSJA",
            "TERYT",
            "KODKARTO10K",
            "RODZAJ",
            "INFORMACJADODATKOWA",
            "KATEGORIAISTNIENIA",
        ]
        _data = {
            "LOKALNYID": "PLACE-1",
            "PRZESTRZENNAZW": "PL.PZGiK.330.BDOT10k",
            "WERSJA": "2025-06-01T12:00:00.000",
            "TERYT": "1465",
            "KODKARTO10K": "0010_821",
            "RODZAJ": "park lub skwer",
            "INFORMACJADODATKOWA": "Pola Mokotowskie",
            "KATEGORIAISTNIENIA": "eksploatowany",
        }

        def get(self, key: str):
            """Zwraca wartość wskazanego atrybutu testowego.

            Return the value of the requested test attribute.
            """
            return self._data.get(key)

    row = _build_place_row(
        FakePlaceFeature(),
        source_layer="OT_KUSK_A",
        category="rekreacja_i_zielen",
        ewkb_hex="0101",
        imported_at=datetime(2026, 1, 1, tzinfo=UTC),
    )
    mapped = dict(zip(PLACE_COPY_COLUMNS, row, strict=True))
    assert mapped["source_layer"] == "OT_KUSK_A"
    assert mapped["category"] == "rekreacja_i_zielen"
    assert mapped["rodzaj"] == "park lub skwer"
    assert mapped["name"] == "Pola Mokotowskie"
    assert mapped["informacja_dodatkowa"] == "Pola Mokotowskie"
    assert mapped["przestrzen_nazw"] == "PL.PZGiK.330.BDOT10k"


def test_bdot_models_inherit_from_ot_obiekt_topograficzny() -> None:
    """Weryfikuje abstrakcyjne dziedziczenie modeli BDOT10k po OTObiektTopograficzny.

    Verify BDOT10k spatial models inherit abstract base fields from OTObiektTopograficzny.
    """
    assert OTObiektTopograficzny._meta.abstract is True
    for model_cls in (AdminArea, Building, Place):
        assert issubclass(model_cls, OTObiektTopograficzny)
    base_field_names = {f.name for f in OTObiektTopograficzny._meta.fields}
    assert {
        "lokalny_id",
        "przestrzen_nazw",
        "wersja",
        "poczatek_wersji_obiektu",
        "koniec_wersji_obiektu",
        "oznaczenie_zmiany",
        "zrodlo_danych",
        "kategoria_istnienia",
        "uwagi",
        "informacja_dodatkowa",
        "kod_karto10k",
        "kod_karto250k",
        "skrot_kartograficzny",
    } <= base_field_names
    assert parse_bdot_datetime("2025-06-01T12:00:00.000") == datetime(2025, 6, 1, 12, 0, tzinfo=UTC)
    assert parse_bdot_datetime(None) is None


def test_format_address_and_prg_row_mapping() -> None:
    """Sprawdza formatowanie adresów i mapowanie rekordu PRG do wiersza COPY.

    Verify Polish address formatting and PRG feature mapping to COPY rows.
    """
    assert (
        format_address("ulica Nowolipie", "27B", "01-002", "Warszawa")
        == "ulica Nowolipie 27B, 01-002 Warszawa"
    )
    assert format_address("ulica Nowolipie", "27B") == "ulica Nowolipie 27B"

    point_2180 = OGRGeometry("POINT (635792.51 488030.15)", srs=2180)
    ct = CoordTransform(SpatialReference(2180), SpatialReference(4326))
    ewkb_hex = _to_wgs84_point_ewkb_hex(point_2180, ct)
    geom = GEOSGeometry(ewkb_hex)
    assert geom.srid == 4326
    assert geom.geom_type == "Point"
    assert 20.5 < geom.x < 21.5
    assert 52.0 < geom.y < 52.5

    class FakePrgFeature:
        """Lekka atrapa obiektu OGR Feature dla punktu adresowego PRG.

        Lightweight mock OGR Feature representing a PRG address point.
        """

        _data = {
            "ID_IIP": "PL.PZGIK.200_1",
            "NAZWA_ULC": "ulica Nowolipie",
            "NUMER_PORZ": "27B",
            "KOD_POCZT": "01-002",
            "NAZWA_MSC": "Warszawa",
            "NAZWA_GMI": "Warszawa",
            "TERYT_GMI": "1465011",
            "ID_ULIC": "14441",
            "ID_SIMC": "0918123",
            "DATA_NAD": None,
        }

        def get(self, key: str):
            """Zwraca wartość wskazanego atrybutu testowego.

            Return the value of the requested test attribute.
            """
            return self._data.get(key)

    row = _build_prg_row(FakePrgFeature(), ewkb_hex, datetime(2026, 1, 1, tzinfo=UTC))
    assert row[0] == "PL.PZGIK.200_1"
    assert row[1] == "ulica Nowolipie"
    assert row[2] == "27B"
    assert row[3] == "01-002"
    assert row[9] == ""
