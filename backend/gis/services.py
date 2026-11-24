"""Serwisy domenowe dla zapytań przestrzennych PostGIS i operacji GIS użytkownika.

Domain services for PostGIS spatial queries and user-scoped GIS operations.
"""

import json
import re
from difflib import get_close_matches
from typing import Any

from django.contrib.gis.geos import GEOSException, GEOSGeometry, Polygon
from django.db import transaction
from django.db.models import Case, Count, F, IntegerField, Q, Value, When

from gis.models import (
    AnalysisSelection,
    Building,
    Place,
    SelectionBuilding,
    SelectionPlace,
    UserArea,
)

SRID_WGS84 = 4326
SRID_PUWG92 = 2180
MAX_USER_AREA_M2 = 100_000_000.0  # 100 km^2 limit MVP
MAX_SELECTION_FEATURES = 5_000
MAX_SEARCH_LIMIT = 20
ALLOWED_LAYERS = frozenset({"buildings", "places"})
ALLOWED_SORT_OPTIONS = frozenset({"relevance", "levels_desc", "levels_asc"})
BUILDING_TYPE_ALIASES: dict[str, tuple[str, ...]] = {
    "sklep": ("handlow", "sklep", "apteka", "dom towarowy"),
    "sklepy": ("handlow", "sklep", "apteka", "dom towarowy"),
    "shop": ("handlow", "sklep", "apteka", "dom towarowy"),
    "shops": ("handlow", "sklep", "apteka", "dom towarowy"),
    "retail": ("handlow", "sklep", "dom towarowy"),
    "szkola": ("szkoła", "oświaty", "przedszkole"),
    "szkoła": ("szkoła", "oświaty", "przedszkole"),
    "szkoly": ("szkoła", "oświaty", "przedszkole"),
    "szkoły": ("szkoła", "oświaty", "przedszkole"),
    "school": ("szkoła", "oświaty", "przedszkole"),
    "dom": ("jednorodzinny", "mieszkal"),
    "domy": ("jednorodzinny", "mieszkal"),
    "blok": ("wielorodzinny",),
    "bloki": ("wielorodzinny",),
    "mieszkania": ("wielorodzinny", "mieszkal"),
    "apartments": ("wielorodzinny",),
    "residential": ("mieszkal", "jednorodzinny", "wielorodzinny"),
    "biuro": ("siedziba firmy", "biur", "urząd"),
    "biura": ("siedziba firmy", "biur", "urząd"),
    "office": ("siedziba firmy", "biur"),
    "szpital": ("szpital", "ochrony zdrowia"),
    "szpitale": ("szpital", "ochrony zdrowia"),
    "restauracja": ("restauracja", "gastronom"),
    "restauracje": ("restauracja", "gastronom"),
    "garaz": ("garaż", "parking"),
    "garaż": ("garaż", "parking"),
    "garaze": ("garaż", "parking"),
    "garaże": ("garaż", "parking"),
    "sport": ("sport", "stadion", "hala widowiskowa", "rekreacy", "basen"),
    "sportowy": ("sport", "stadion", "hala widowiskowa", "rekreacy", "basen"),
    "sportowa": ("sport", "stadion", "hala widowiskowa", "rekreacy", "basen"),
    "sportowe": ("sport", "stadion", "hala widowiskowa", "rekreacy", "basen"),
    "obiekt sportowy": ("sport", "stadion", "hala widowiskowa", "rekreacy", "basen"),
    "obiekty sportowe": ("sport", "stadion", "hala widowiskowa", "rekreacy", "basen"),
    "budynek sportowy": ("sport", "stadion", "hala widowiskowa"),
    "budynki sportowe": ("sport", "stadion", "hala widowiskowa"),
    "stadion": ("stadion", "hala sportowa", "hala widowiskowa", "kompleks sportowo"),
    "stadium": ("stadion", "hala sportowa", "hala widowiskowa", "kompleks sportowo"),
    "sport hall": ("hala sportowa", "hala widowiskowa"),
    "sport_hall": ("hala sportowa", "hala widowiskowa"),
    "sports hall": ("hala sportowa", "hala widowiskowa"),
    "hala": ("hala sportowa", "hala widowiskowa", "hala wystawowa"),
    "muzeum": ("muzeum", "galeria sztuki", "wystaw"),
    "muzea": ("muzeum", "galeria sztuki", "wystaw"),
    "teatr": ("teatr", "opera", "filharmonia", "dom kultury", "kino"),
    "kultura": ("teatr", "opera", "filharmonia", "dom kultury", "muzeum", "biblioteka"),
    "kosciol": ("kościół", "kaplica", "cerkiew", "klasztor", "sanktuarium"),
    "kościół": ("kościół", "kaplica", "cerkiew", "klasztor", "sanktuarium"),
    "park": ("park", "skwer", "ogród"),
    "parki": ("park", "skwer", "ogród"),
    "skwer": ("skwer", "park"),
    "przystanek": ("przystanek", "stacja", "dworzec", "metro"),
    "stacja": ("stacja", "dworzec", "metro", "przystanek"),
    "station": ("stacja", "dworzec", "metro", "przystanek"),
    "metro": ("metro",),
    "dworzec": ("dworzec", "stacja"),
}
LANDMARK_GENERIC_FILTER_TERMS = frozenset(
    {
        "ciekawe",
        "ciekawe obiekty",
        "ciekawe miejsca",
        "coś ciekawego",
        "cos ciekawego",
        "atrakcje",
        "landmark",
        "landmarks",
        "highlights",
    }
)
_ROUTINE_BUILDING_TYPES = (
    "budynek jednorodzinny",
    "budynek wielorodzinny",
    "garaż",
    "budynek gospodarczy",
    "wiata",
    "",
)
_COMMERCIAL_UTILITY_TYPES = (
    "obiekt handlowo-usługowy",
    "siedziba firmy lub firm",
    "produkcyjny",
    "magazyn",
    "warsztat remontowo-naprawczy",
    "stacja transformatorowa",
    "stacja gazowa",
    "stacja pomp",
)
_STOP_QUERY_WORDS = frozenset(
    {"obiekt", "obiekty", "budynek", "budynki", "miejsce", "miejsca", "ulica", "obszar"}
)
_GENERAL_FUNCTION_KEYWORDS = frozenset({"oświaty", "mieszkal", "handlow"})
_LANDMARK_BUILDING_TYPES = (
    "hala sportowa",
    "hala widowiskowa",
    "hala wystawowa",
    "muzeum",
    "galeria sztuki",
    "teatr",
    "opera",
    "filharmonia",
    "kino",
    "dom kultury",
    "dworzec kolejowy",
    "kościół",
    "kaplica",
    "cerkiew",
    "klasztor",
    "sanktuarium",
    "zamek",
    "pałac",
)
_SECONDARY_PUBLIC_TYPES = (
    "szkoła wyższa",
    "biblioteka",
    "szpital",
    "hotel",
    "restauracja",
)


class InvalidGeometryError(ValueError):
    """Wyjątek zgłaszany, gdy poligon nie przejdzie walidacji topologii lub limitu powierzchni.

    Raised when an uploaded polygon geometry fails validation or size limits.
    """


class UnsupportedLayerError(ValueError):
    """Wyjątek zgłaszany przy próbie odpytania warstwy spoza dozwolonej listy.

    Raised when an operation requests a GIS layer outside the allowlist.
    """


class AreaNotFoundError(LookupError):
    """Wyjątek zgłaszany, gdy obszar nie istnieje lub należy do innego użytkownika.

    Raised when a user area does not exist or belongs to another user.
    """


class SelectionNotFoundError(LookupError):
    """Wyjątek zgłaszany, gdy selekcja nie istnieje lub należy do innego użytkownika.

    Raised when a selection does not exist or belongs to another user.
    """


def calculate_area_m2(geom: Polygon) -> float:
    """Oblicza powierzchnię poligonu w metrach kwadratowych w układzie PUWG 1992 (EPSG:2180).

    Calculate metric area in square meters using PUWG 1992 (EPSG:2180).
    """
    projected = geom.clone()
    projected.srid = SRID_WGS84
    projected.transform(SRID_PUWG92)
    return round(float(projected.area), 2)


def parse_and_validate_polygon(raw_geometry: dict[str, Any] | str) -> Polygon:
    """Parsuje geometrię GeoJSON Polygon, sprawdza poprawność topologiczną i limit rozmiaru.

    Parse GeoJSON polygon geometry, verify validity, and enforce area limits.
    """
    payload = json.dumps(raw_geometry) if isinstance(raw_geometry, dict) else raw_geometry
    try:
        geom = GEOSGeometry(payload, srid=SRID_WGS84)
    except (GEOSException, TypeError, ValueError) as exc:
        raise InvalidGeometryError("Nieprawidłowa geometria GeoJSON.") from exc

    if not isinstance(geom, Polygon) or geom.geom_type != "Polygon":
        raise InvalidGeometryError("Obsługiwana jest wyłącznie geometria typu Polygon.")

    if geom.empty or not geom.valid:
        raise InvalidGeometryError(f"Poligon jest niepoprawny topologicznie: {geom.valid_reason}")

    area_m2 = calculate_area_m2(geom)
    if area_m2 <= 0:
        raise InvalidGeometryError("Poligon musi mieć dodatnią powierzchnię.")
    if area_m2 > MAX_USER_AREA_M2:
        max_km2 = MAX_USER_AREA_M2 / 1_000_000.0
        raise InvalidGeometryError(f"Obszar przekracza dopuszczalny limit {max_km2:.0f} km².")

    return geom


def create_user_area(
    *,
    owner: Any,
    name: str,
    geometry: Polygon,
    description: str = "",
) -> UserArea:
    """Zapisuje zwalidowany obiekt UserArea wraz z obliczoną powierzchnią metryczną.

    Create a validated UserArea with calculated metric area.
    """
    return UserArea.objects.create(
        owner=owner,
        name=name.strip(),
        description=description.strip(),
        geom=geometry,
        area_m2=calculate_area_m2(geometry),
    )


def update_user_area(
    area: UserArea,
    *,
    name: str | None = None,
    description: str | None = None,
    geometry: Polygon | None = None,
) -> UserArea:
    """Aktualizuje pola UserArea i przelicza powierzchnię po zmianie geometrii.

    Update UserArea fields and recalculate metric area when geometry changes.
    """
    if name is not None:
        area.name = name.strip()
    if description is not None:
        area.description = description.strip()
    if geometry is not None:
        area.geom = geometry
        area.area_m2 = calculate_area_m2(geometry)
    area.save()
    return area


def _validate_layer(layer_name: str) -> str:
    """Normalizuje nazwę warstwy i weryfikuje ją względem dozwolonego zbioru ALLOWED_LAYERS.

    Normalize a layer name and verify that it belongs to ALLOWED_LAYERS.
    """
    normalized = layer_name.strip().lower()
    if normalized not in ALLOWED_LAYERS:
        allowed = ", ".join(sorted(ALLOWED_LAYERS))
        raise UnsupportedLayerError(f"Niedozwolona warstwa '{layer_name}'. Dozwolone: {allowed}.")
    return normalized


def _get_owned_area(user_id: int, area_id: int) -> UserArea:
    """Pobiera obszar użytkownika o podanym ID lub zgłasza brak dostępu.

    Fetch an owned UserArea by ID or raise AreaNotFoundError.
    """
    area = UserArea.objects.filter(id=area_id, owner_id=user_id).first()
    if area is None:
        raise AreaNotFoundError(f"Nie znaleziono obszaru o ID {area_id} lub brak dostępu.")
    return area


def _get_owned_selection(user_id: int, selection_id: int) -> AnalysisSelection:
    """Pobiera selekcję użytkownika o podanym ID lub zgłasza brak dostępu.

    Fetch an owned AnalysisSelection by ID or raise SelectionNotFoundError.
    """
    selection = AnalysisSelection.objects.filter(id=selection_id, owner_id=user_id).first()
    if selection is None:
        raise SelectionNotFoundError(
            f"Nie znaleziono selekcji o ID {selection_id} lub brak dostępu."
        )
    return selection


def _resolve_alias_keywords(cleaned_type: str) -> tuple[str, ...] | None:
    """Dopasowuje potoczną nazwę typu lub literówkę do słów kluczowych BDOT10k.

    Resolve colloquial type queries or minor typos to BDOT10k keyword aliases.
    """
    lowered = cleaned_type.lower()
    keywords = BUILDING_TYPE_ALIASES.get(lowered)
    if keywords:
        return keywords
    tokens = [tok for tok in re.findall(r"[a-zA-ZąćęłńóśźżĄĆĘŁŃÓŚŹŻ]+", lowered) if len(tok) >= 4]
    for tok in tokens:
        if tok in BUILDING_TYPE_ALIASES:
            return BUILDING_TYPE_ALIASES[tok]
    fuzzy = get_close_matches(lowered, BUILDING_TYPE_ALIASES.keys(), n=1, cutoff=0.72)
    if fuzzy:
        return BUILDING_TYPE_ALIASES[fuzzy[0]]
    for tok in reversed(tokens):
        fuzzy_tok = get_close_matches(tok, BUILDING_TYPE_ALIASES.keys(), n=1, cutoff=0.72)
        if fuzzy_tok:
            return BUILDING_TYPE_ALIASES[fuzzy_tok[0]]
    return None


def _building_type_filter(building_type: str | None) -> Q | None:
    """Buduje warunek Q filtrujący budynki po typie, funkcji szczegółowej i nazwie.

    Build a Django Q filter matching buildings by type, detailed function, and name.
    """
    if not building_type:
        return None
    cleaned_type = building_type.strip()
    lowered_type = cleaned_type.lower()
    if not lowered_type or lowered_type in LANDMARK_GENERIC_FILTER_TERMS:
        return None
    if lowered_type == "unspecified":
        return Q(building_type="")
    keywords = _resolve_alias_keywords(cleaned_type)
    if keywords:
        q = Q()
        for kw in keywords:
            kw_q = (
                Q(building_type__icontains=kw)
                | Q(funkcja_szczegolowa__icontains=kw)
                | Q(informacja_dodatkowa__icontains=kw)
                | Q(name__icontains=kw)
            )
            if kw in _GENERAL_FUNCTION_KEYWORDS:
                kw_q |= Q(funkcja_ogolna__icontains=kw)
            q |= kw_q
        return q
    return (
        Q(building_type__iexact=cleaned_type)
        | Q(funkcja_ogolna__iexact=cleaned_type)
        | Q(funkcja_szczegolowa__iexact=cleaned_type)
        | Q(funkcja_szczegolowa__istartswith=f"{cleaned_type}|")
        | Q(funkcja_szczegolowa__iendswith=f"|{cleaned_type}")
        | Q(funkcja_szczegolowa__icontains=f"|{cleaned_type}|")
    )


def _extract_query_stems(cleaned_query: str) -> list[str]:
    """Wydobywa rdzenie znaczących słów z zapytania tekstowego na potrzeby fallbacku.

    Extract meaningful word stems from a text query for fallback matching.
    """
    tokens = re.findall(r"[a-zA-Z0-9ąćęłńóśźżĄĆĘŁŃÓŚŹŻ]+", cleaned_query.lower())
    stems: list[str] = []
    for tok in tokens:
        if len(tok) < 4 or tok in _STOP_QUERY_WORDS:
            continue
        stem = tok[:6] if len(tok) >= 8 else (tok[:-1] if len(tok) >= 6 else tok)
        if stem not in stems:
            stems.append(stem)
    return stems


def _apply_name_query(qs, name_query: str | None, *, is_place: bool):
    """Filtruje QuerySet po nazwie, informacji dodatkowej lub ulicy z fallbackiem po rdzeniach.

    Filter a QuerySet by name, extra info, or street with token-stem fallback.
    """
    if not name_query:
        return qs
    cleaned_query = name_query.strip()
    if not cleaned_query:
        return qs

    def _build_field_q(term: str) -> Q:
        """Buduje warunek Q dopasowania frazy tekstowej dla miejsca lub budynku.

        Build a Q expression matching text fields for a place or building.
        """
        if is_place:
            return Q(name__icontains=term) | Q(rodzaj__icontains=term)
        return (
            Q(name__icontains=term)
            | Q(informacja_dodatkowa__icontains=term)
            | Q(funkcja_szczegolowa__icontains=term)
            | Q(address_points__ulica__icontains=term)
        )

    matched = qs.filter(_build_field_q(cleaned_query))
    if not is_place:
        matched = matched.distinct()
    if matched.exists():
        return matched

    stems = _extract_query_stems(cleaned_query)
    if len(stems) >= 2:
        and_q = Q()
        for stem in stems:
            and_q &= _build_field_q(stem)
        and_matched = qs.filter(and_q)
        if not is_place:
            and_matched = and_matched.distinct()
        if and_matched.exists():
            return and_matched

        or_name_q = Q()
        for stem in stems:
            if is_place:
                or_name_q |= Q(name__icontains=stem)
            else:
                or_name_q |= Q(name__icontains=stem) | Q(informacja_dodatkowa__icontains=stem)
        or_matched = qs.filter(or_name_q)
        if not is_place:
            or_matched = or_matched.distinct()
        if or_matched.exists():
            return or_matched

    return matched


def _filtered_buildings_in_area(
    area: UserArea,
    *,
    building_type: str | None = None,
    name_query: str | None = None,
):
    """Zwraca QuerySet budynków przecinających obszar po zastosowaniu filtrów typu i nazwy.

    Return buildings intersecting the user area after applying type and name filters.
    """
    qs = Building.objects.filter(geom__intersects=area.geom)
    type_q = _building_type_filter(building_type)
    if type_q is not None:
        matched_qs = qs.filter(type_q).distinct()
        if matched_qs.exists():
            qs = matched_qs
        else:
            cleaned = building_type.strip()  # type: ignore[union-attr]
            text_qs = qs.filter(
                Q(building_type__icontains=cleaned)
                | Q(funkcja_ogolna__icontains=cleaned)
                | Q(funkcja_szczegolowa__icontains=cleaned)
                | Q(informacja_dodatkowa__icontains=cleaned)
                | Q(name__icontains=cleaned)
            )
            qs = text_qs if text_qs.exists() else _apply_name_query(qs, cleaned, is_place=False)

    if not name_query:
        return qs

    named_qs = _apply_name_query(qs, name_query, is_place=False)
    if named_qs.exists() or type_q is not None:
        return named_qs

    fallback_type_q = _building_type_filter(name_query)
    if fallback_type_q is not None:
        return qs.filter(fallback_type_q).distinct()
    return named_qs


def _filtered_places_in_area(
    area: UserArea,
    *,
    building_type: str | None = None,
    name_query: str | None = None,
):
    """Zwraca QuerySet miejsc i POI BDOT10k przecinających obszar użytkownika.

    Return BDOT10k places and POIs intersecting the user area with optional filters.
    """
    qs = Place.objects.filter(geom__intersects=area.geom)
    if building_type:
        cleaned = building_type.strip()
        lowered = cleaned.lower()
        if lowered not in LANDMARK_GENERIC_FILTER_TERMS:
            alias_keywords = _resolve_alias_keywords(cleaned)
            if alias_keywords:
                alias_q = Q()
                for kw in alias_keywords:
                    alias_q |= (
                        Q(rodzaj__icontains=kw) | Q(category__icontains=kw) | Q(name__icontains=kw)
                    )
                qs = qs.filter(alias_q)
            else:
                qs = qs.filter(Q(rodzaj__icontains=cleaned) | Q(category__icontains=cleaned))
    if not name_query:
        return qs
    named_qs = _apply_name_query(qs, name_query, is_place=True)
    if named_qs.exists() or building_type:
        return named_qs
    alias_keywords = _resolve_alias_keywords(name_query.strip())
    if alias_keywords:
        alias_q = Q()
        for kw in alias_keywords:
            alias_q |= Q(rodzaj__icontains=kw) | Q(category__icontains=kw) | Q(name__icontains=kw)
        return qs.filter(alias_q)
    return named_qs


def _summarize_queryset(qs, *, group_field: str) -> tuple[int, dict[str, int]]:
    """Zlicza łączną liczbę obiektów oraz rozkład liczności według wskazanego pola.

    Count total objects and compute a per-category breakdown by the given field.
    """
    rows = qs.values(group_field).annotate(total=Count("id", distinct=True)).order_by("-total")
    categories: dict[str, int] = {}
    total_count = 0
    for row in rows:
        label = row[group_field] or "unspecified"
        count = int(row["total"])
        categories[label] = categories.get(label, 0) + count
        total_count += count
    return total_count, categories


def _persist_selection(
    *,
    user_id: int,
    area: UserArea,
    layer_name: str,
    operation: str,
    filters: dict[str, Any],
    qs,
) -> tuple[AnalysisSelection, int, dict[str, int], bool]:
    """Zapisuje AnalysisSelection wraz z powiązanymi budynkami lub miejscami w bazie.

    Persist an AnalysisSelection along with its matched buildings or places.
    """
    group_field = "rodzaj" if layer_name == "places" else "building_type"
    total_count, categories = _summarize_queryset(qs, group_field=group_field)
    truncated = total_count > MAX_SELECTION_FEATURES
    feature_ids = list(qs.order_by("id").values_list("id", flat=True)[:MAX_SELECTION_FEATURES])

    with transaction.atomic():
        selection = AnalysisSelection.objects.create(
            owner_id=user_id,
            area=area,
            layer_name=layer_name,
            operation=operation,
            filters_json=filters,
            feature_count=total_count,
            summary_json=categories,
        )
        if feature_ids:
            if layer_name == "places":
                SelectionPlace.objects.bulk_create(
                    [SelectionPlace(selection=selection, place_id=pid) for pid in feature_ids],
                    batch_size=1000,
                )
            else:
                SelectionBuilding.objects.bulk_create(
                    [
                        SelectionBuilding(selection=selection, building_id=bid)
                        for bid in feature_ids
                    ],
                    batch_size=1000,
                )

    return selection, total_count, categories, truncated


def select_buildings_by_polygon(
    *,
    user_id: int,
    area_id: int,
    layer_name: str = "buildings",
    building_type: str | None = None,
    name_query: str | None = None,
) -> dict[str, Any]:
    """Wybiera budynki lub miejsca przecinające obszar użytkownika i zwraca podsumowanie.

    Select buildings or places intersecting the user's area and return summary.
    """
    normalized_layer = _validate_layer(layer_name)
    area = _get_owned_area(user_id, area_id)
    qs = (
        _filtered_places_in_area(area, building_type=building_type, name_query=name_query)
        if normalized_layer == "places"
        else _filtered_buildings_in_area(area, building_type=building_type, name_query=name_query)
    )
    filters = {
        k: v for k, v in {"building_type": building_type, "name_query": name_query}.items() if v
    }
    selection, total_count, categories, truncated = _persist_selection(
        user_id=user_id,
        area=area,
        layer_name=normalized_layer,
        operation="select_by_polygon",
        filters=filters,
        qs=qs,
    )
    return {
        "selection_id": selection.id,
        "area_id": area.id,
        "layer_name": normalized_layer,
        "total_count": total_count,
        "categories": categories,
        "truncated": truncated,
    }


def search_buildings(
    *,
    user_id: int,
    area_id: int,
    layer_name: str = "buildings",
    building_type: str | None = None,
    name_query: str | None = None,
    sort_by: str | None = None,
    limit: int = 20,
) -> dict[str, Any]:
    """Wyszukuje budynki lub miejsca w obszarze z filtrowaniem i zwraca próbki atrybutów.

    Search buildings or places within a user's area with filters and return samples.
    """
    normalized_layer = _validate_layer(layer_name)
    area = _get_owned_area(user_id, area_id)
    capped_limit = max(1, min(limit, MAX_SEARCH_LIMIT))
    normalized_sort = (sort_by or "relevance").strip().lower()
    if normalized_sort not in ALLOWED_SORT_OPTIONS:
        normalized_sort = "relevance"

    qs = (
        _filtered_places_in_area(area, building_type=building_type, name_query=name_query)
        if normalized_layer == "places"
        else _filtered_buildings_in_area(area, building_type=building_type, name_query=name_query)
    )
    filters = {
        k: v
        for k, v in {
            "building_type": building_type,
            "name_query": name_query,
            "sort_by": normalized_sort if normalized_sort != "relevance" else None,
            "limit": capped_limit,
        }.items()
        if v is not None
    }
    selection, total_count, categories, truncated = _persist_selection(
        user_id=user_id,
        area=area,
        layer_name=normalized_layer,
        operation="search_features",
        filters=filters,
        qs=qs,
    )
    samples: list[dict[str, Any]] = []
    if normalized_layer == "places":
        ordered_places = qs.annotate(
            _interest_rank=Case(
                When(source_layer__in=("OT_KUZA_A", "OT_KUSK_A"), name__gt="", then=Value(0)),
                When(
                    Q(source_layer__in=("OT_KUZA_A", "OT_KUSK_A"))
                    | Q(source_layer="OT_OIOR_P", name__gt="")
                    | Q(rodzaj__in=("wejście do stacji metra", "stacja lub przystanek kolejowy")),
                    then=Value(1),
                ),
                When(source_layer="OT_OIOR_P", then=Value(2)),
                default=Value(3),
                output_field=IntegerField(),
            )
        ).order_by("_interest_rank", "id")
        for p in ordered_places[:capped_limit]:
            samples.append(
                {
                    "id": p.id,
                    "lokalny_id": p.lokalny_id,
                    "name": p.name,
                    "building_type": p.rodzaj or "unspecified",
                    "category": p.category,
                    "source_layer": p.source_layer,
                    "kategoria_istnienia": p.kategoria_istnienia,
                }
            )
    else:
        if normalized_sort == "levels_desc":
            ordered_buildings = qs.order_by(F("levels").desc(nulls_last=True), "id")
        elif normalized_sort == "levels_asc":
            ordered_buildings = qs.order_by(F("levels").asc(nulls_last=True), "id")
        else:
            has_name_or_info = Q(name__gt="") | Q(informacja_dodatkowa__gt="")
            is_routine = Q(building_type__in=_ROUTINE_BUILDING_TYPES)
            is_commercial = Q(building_type__in=_COMMERCIAL_UTILITY_TYPES)
            is_landmark = Q(building_type__in=_LANDMARK_BUILDING_TYPES)
            is_secondary_public = Q(building_type__in=_SECONDARY_PUBLIC_TYPES)
            ordered_buildings = qs.annotate(
                _interest_rank=Case(
                    When(has_name_or_info & is_landmark, then=Value(0)),
                    When(is_landmark, then=Value(1)),
                    When(has_name_or_info & is_secondary_public, then=Value(2)),
                    When(has_name_or_info & ~is_routine & ~is_commercial, then=Value(3)),
                    When(~is_routine & ~is_commercial, then=Value(4)),
                    When(has_name_or_info & ~is_routine, then=Value(5)),
                    When(~is_routine, then=Value(6)),
                    default=Value(7),
                    output_field=IntegerField(),
                )
            ).order_by("_interest_rank", "id")
        sampled_buildings = list(
            ordered_buildings.prefetch_related("address_points")[:capped_limit]
        )
        for b in sampled_buildings:
            addresses = sorted(
                {addr for ap in b.address_points.all() if (addr := ap.formatted_address)}
            )
            samples.append(
                {
                    "id": b.id,
                    "lokalny_id": b.lokalny_id,
                    "idegib": b.idegib,
                    "name": b.name or b.informacja_dodatkowa,
                    "informacja_dodatkowa": (
                        b.informacja_dodatkowa
                        if b.name and b.informacja_dodatkowa != b.name
                        else ""
                    ),
                    "building_type": b.building_type or "unspecified",
                    "funkcja_ogolna": b.funkcja_ogolna,
                    "funkcja_szczegolowa": b.funkcja_szczegolowa,
                    "kod_kst": b.kod_kst,
                    "levels": b.levels,
                    "kategoria_istnienia": b.kategoria_istnienia,
                    "addresses": addresses,
                }
            )
    return {
        "selection_id": selection.id,
        "area_id": area.id,
        "total_count": total_count,
        "categories": categories,
        "matched_samples": samples,
        "truncated": truncated,
    }


def count_buildings(
    *,
    user_id: int,
    area_id: int | None = None,
    selection_id: int | None = None,
    building_type: str | None = None,
) -> dict[str, Any]:
    """Zlicza budynki w granicach obszaru użytkownika lub w zapisanej selekcji.

    Count buildings inside a user area or an existing selection.
    """
    if area_id is None and selection_id is None:
        raise ValueError("Podaj area_id lub selection_id.")

    if selection_id is not None:
        selection = _get_owned_selection(user_id, selection_id)
        qs = selection.buildings.all()
        if building_type:
            cleaned = building_type.strip()
            qs = (
                qs.filter(building_type="")
                if cleaned.lower() == "unspecified"
                else qs.filter(building_type__iexact=cleaned)
            )
        return {
            "area_id": selection.area_id,
            "selection_id": selection.id,
            "building_type": building_type,
            "total_count": qs.count(),
        }

    assert area_id is not None
    area = _get_owned_area(user_id, area_id)
    qs = _filtered_buildings_in_area(area, building_type=building_type)
    return {
        "area_id": area.id,
        "selection_id": None,
        "building_type": building_type,
        "total_count": qs.count(),
    }


def summarize_selection_for_user(*, user_id: int, selection_id: int) -> dict[str, Any]:
    """Zwraca zapisane podsumowanie liczby obiektów i kategorii dla selekcji użytkownika.

    Return summary counts and category breakdown for an owned selection.
    """
    selection = _get_owned_selection(user_id, selection_id)
    return {
        "selection_id": selection.id,
        "area_id": selection.area_id,
        "layer_name": selection.layer_name,
        "total_count": selection.feature_count,
        "categories": selection.summary_json,
        "truncated": selection.feature_count > MAX_SELECTION_FEATURES,
    }


def calculate_user_area_metrics(*, user_id: int, area_id: int) -> dict[str, Any]:
    """Zwraca powierzchnię obszaru użytkownika w m² i ha w układzie EPSG:2180.

    Return metric area (m^2 and hectares) in EPSG:2180 for an owned UserArea.
    """
    area = _get_owned_area(user_id, area_id)
    area_m2 = area.area_m2 or calculate_area_m2(area.geom)
    return {
        "area_id": area.id,
        "area_name": area.name,
        "area_m2": round(float(area_m2), 2),
        "area_ha": round(float(area_m2) / 10_000.0, 4),
    }


def get_selection_geojson(*, user_id: int, selection_id: int) -> dict[str, Any]:
    """Zwraca kolekcję GeoJSON FeatureCollection dla zapisanej selekcji użytkownika.

    Return GeoJSON FeatureCollection of buildings or places in an owned selection.
    """
    selection = _get_owned_selection(user_id, selection_id)
    features = []
    if selection.layer_name == "places":
        for place in selection.places.order_by("id"):
            features.append(
                {
                    "type": "Feature",
                    "id": place.id,
                    "geometry": json.loads(place.geom.geojson),
                    "properties": {
                        "feature_kind": "place",
                        "id": place.id,
                        "lokalny_id": place.lokalny_id,
                        "name": place.name,
                        "building_type": place.rodzaj or "unspecified",
                        "category": place.category,
                        "source_layer": place.source_layer,
                        "kategoria_istnienia": place.kategoria_istnienia,
                    },
                }
            )
    else:
        buildings = selection.buildings.order_by("id").prefetch_related("address_points")
        for building in buildings:
            addresses = sorted(
                {addr for ap in building.address_points.all() if (addr := ap.formatted_address)}
            )
            features.append(
                {
                    "type": "Feature",
                    "id": building.id,
                    "geometry": json.loads(building.geom.geojson),
                    "properties": {
                        "feature_kind": "building",
                        "id": building.id,
                        "lokalny_id": building.lokalny_id,
                        "idegib": building.idegib,
                        "kod_kst": building.kod_kst,
                        "name": building.name,
                        "informacja_dodatkowa": building.informacja_dodatkowa,
                        "building_type": building.building_type or "unspecified",
                        "funkcja_ogolna": building.funkcja_ogolna,
                        "funkcja_szczegolowa": building.funkcja_szczegolowa,
                        "levels": building.levels,
                        "kategoria_istnienia": building.kategoria_istnienia,
                        "address": "; ".join(addresses),
                    },
                }
            )
    return {
        "type": "FeatureCollection",
        "selection_id": selection.id,
        "feature_count": selection.feature_count,
        "features": features,
    }
