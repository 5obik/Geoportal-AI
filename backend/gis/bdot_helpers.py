import re
import struct
from datetime import UTC, datetime
from typing import Any

SRID_WGS84 = 4326
WKB_SRID_FLAG = 0x20000000
SMALLINT_MIN = -32768
SMALLINT_MAX = 32767
IGNORED_NAMES = {"fixme", "none", "brak", "-"}
NUMBER_RE = re.compile(r"[-+]?\d+(?:[.,]\d+)?")

BDOT_BASE_COPY_COLUMNS: tuple[str, ...] = (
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
    "teryt",
    "imported_at",
)


def to_ewkb_hex(wkb_input: bytes | memoryview | str, srid: int = SRID_WGS84) -> str:
    """Konwertuje geometrię ISO WKB (bytes/memoryview/hex) do PostGIS EWKB hex z SRID.

    Convert ISO WKB (bytes, memoryview, or hex string) into PostGIS EWKB hex with SRID.
    """
    raw = bytes.fromhex(wkb_input) if isinstance(wkb_input, str) else bytes(wkb_input)
    endian = "<" if raw[0] == 1 else ">"
    wkb_type = struct.unpack(f"{endian}I", raw[1:5])[0] | WKB_SRID_FLAG
    ewkb = raw[0:1] + struct.pack(f"{endian}II", wkb_type, srid) + raw[5:]
    return ewkb.hex()


def clean_name(raw: str | None, *, max_len: int = 100) -> str:
    """Normalizuje atrybuty NAZWA / INFORMACJADODATKOWA z BDOT10k i usuwa wartości zastępcze.

    Normalize BDOT10k NAZWA/INFORMACJADODATKOWA attributes and strip placeholders.
    """
    if not raw:
        return ""
    value = raw.strip()
    if value.lower() in IGNORED_NAMES:
        return ""
    return value[:max_len]


def parse_smallint(raw: str | None) -> int | None:
    """Wydobywa liczbę całkowitą z tekstu z ograniczeniem do zakresu PostgreSQL SMALLINT.

    Extract an integer clamped to PostgreSQL SMALLINT range.
    """
    if not raw:
        return None
    match = NUMBER_RE.search(raw)
    if not match:
        return None
    try:
        value = round(float(match.group(0).replace(",", ".")))
    except ValueError:
        return None
    if SMALLINT_MIN <= value <= SMALLINT_MAX:
        return value
    return None


def format_address(
    ulica: str | None,
    numer: str | None,
    kod_pocztowy: str | None = "",
    miejscowosc: str | None = "",
) -> str:
    """Formatuje polski adres pocztowy na podstawie atrybutów punktu adresowego PRG.

    Format a Polish street address from PRG attributes.
    """
    street = (ulica or "").strip()
    number = (numer or "").strip()
    postcode = (kod_pocztowy or "").strip()
    city = (miejscowosc or "").strip()

    street_part = " ".join(part for part in (street, number) if part)
    city_part = " ".join(part for part in (postcode, city) if part)
    if street_part and city_part:
        return f"{street_part}, {city_part}"
    return street_part or city_part


def safe_feat_get(feat: Any, field_name: str) -> Any:
    """Bezpiecznie odczytuje atrybut obiektu OGR Feature lub atrapy bez błędu KeyError.

    Safely read a GDAL OGR feature field or dict-backed mock without KeyError.
    """
    fields = getattr(feat, "fields", None)
    if fields is not None and field_name not in fields:
        return None
    try:
        return feat.get(field_name)
    except (IndexError, KeyError):
        return None


def parse_bdot_datetime(raw: Any) -> datetime | None:
    """Parsuje znacznik czasu ISO z BDOT10k do świadomego strefy UTC obiektu datetime.

    Parse a BDOT10k ISO timestamp into an aware UTC datetime, returning None if invalid.
    """
    if not raw:
        return None
    if isinstance(raw, datetime):
        return raw if raw.tzinfo is not None else raw.replace(tzinfo=UTC)
    text = str(raw).strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = f"{text[:-1]}+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


def extract_bdot_base_values(feat: Any, imported_at: datetime) -> tuple[Any, ...]:
    """Wydobywa krotkę bazowych atrybutów OT_ObiektTopograficzny zgodną z COPY.

    Extract OT_ObiektTopograficzny base columns aligned with BDOT_BASE_COPY_COLUMNS.
    """
    return (
        str(safe_feat_get(feat, "LOKALNYID") or "").strip()[:64],
        str(safe_feat_get(feat, "PRZESTRZENNAZW") or "").strip()[:100],
        parse_bdot_datetime(safe_feat_get(feat, "WERSJA")),
        parse_bdot_datetime(safe_feat_get(feat, "POCZATEKWERSJIOBIEKTU")),
        parse_bdot_datetime(safe_feat_get(feat, "KONIECWERSJIOBIEKTU")),
        str(safe_feat_get(feat, "OZNACZENIEZMIANY") or "").strip()[:100],
        str(safe_feat_get(feat, "ZRODLODANYCHGEOMETRYCZNYCH") or "").strip()[:40],
        str(safe_feat_get(feat, "KATEGORIAISTNIENIA") or "").strip()[:40],
        str(safe_feat_get(feat, "UWAGI") or "").strip(),
        str(safe_feat_get(feat, "INFORMACJADODATKOWA") or "").strip(),
        str(safe_feat_get(feat, "KODKARTO10K") or "").strip()[:20],
        str(safe_feat_get(feat, "KODKARTO250K") or "").strip()[:20],
        str(safe_feat_get(feat, "SKROTKARTOGRAFICZNY") or "").strip()[:32],
        str(safe_feat_get(feat, "TERYT") or "").strip()[:10],
        imported_at,
    )
