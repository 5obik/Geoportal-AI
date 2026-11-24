from django.contrib.gis import admin

from gis.models import (
    AddressPoint,
    AdminArea,
    AnalysisSelection,
    Building,
    Place,
    SelectionBuilding,
    SelectionPlace,
    UserArea,
)

# Register your models here.


@admin.register(AdminArea)
class AdminAreaAdmin(admin.GISModelAdmin):
    """Konfiguracja panelu administracyjnego dla jednostek podziału terytorialnego BDOT10k.

    Django admin configuration for BDOT10k administrative areas.
    """

    list_display = ("id", "name", "rodzaj", "teryt", "admin_level", "przestrzen_nazw")
    list_filter = ("admin_level", "rodzaj", "kategoria_istnienia")
    search_fields = ("name", "teryt", "lokalny_id", "oznaczenie_zmiany")


@admin.register(Building)
class BuildingAdmin(admin.GISModelAdmin):
    """Konfiguracja panelu administracyjnego dla budynków BDOT10k (OT_BUBD_A).

    Django admin configuration for BDOT10k buildings (OT_BUBD_A).
    """

    list_display = (
        "id",
        "idegib",
        "building_type",
        "funkcja_ogolna",
        "funkcja_szczegolowa",
        "name",
        "informacja_dodatkowa",
        "levels",
        "wersja",
    )
    list_filter = ("funkcja_ogolna", "kategoria_istnienia", "zrodlo_danych", "building_type")
    search_fields = (
        "name",
        "informacja_dodatkowa",
        "idegib",
        "lokalny_id",
        "building_type",
        "funkcja_szczegolowa",
        "funkcja_ogolna",
        "oznaczenie_zmiany",
    )


@admin.register(Place)
class PlaceAdmin(admin.GISModelAdmin):
    """Konfiguracja panelu administracyjnego dla miejsc i POI BDOT10k.

    Django admin configuration for BDOT10k places and POI layers.
    """

    list_display = ("id", "name", "rodzaj", "category", "source_layer", "kategoria_istnienia")
    list_filter = ("category", "source_layer", "kategoria_istnienia", "rodzaj")
    search_fields = ("name", "informacja_dodatkowa", "rodzaj", "lokalny_id", "oznaczenie_zmiany")


@admin.register(AddressPoint)
class AddressPointAdmin(admin.GISModelAdmin):
    """Konfiguracja panelu administracyjnego dla punktów adresowych PRG.

    Django admin configuration for PRG address points.
    """

    list_display = ("id", "ulica", "numer", "kod_pocztowy", "miejscowosc", "building")
    search_fields = ("ulica", "numer", "kod_pocztowy", "id_iip")
    raw_id_fields = ("building",)


@admin.register(UserArea)
class UserAreaAdmin(admin.GISModelAdmin):
    """Konfiguracja panelu administracyjnego dla obszarów zapisanych przez użytkowników.

    Django admin configuration for user-saved map areas.
    """

    list_display = ("id", "name", "owner", "area_m2", "created_at")
    search_fields = ("name", "owner__username")


@admin.register(AnalysisSelection)
class AnalysisSelectionAdmin(admin.ModelAdmin):
    """Konfiguracja panelu administracyjnego dla wyników selekcji przestrzennych.

    Django admin configuration for saved spatial analysis selections.
    """

    list_display = ("id", "owner", "area", "layer_name", "operation", "feature_count", "created_at")
    list_filter = ("layer_name", "operation")


@admin.register(SelectionBuilding)
class SelectionBuildingAdmin(admin.ModelAdmin):
    """Konfiguracja panelu administracyjnego dla powiązań selekcji z budynkami.

    Django admin configuration for selection-to-building link records.
    """

    list_display = ("id", "selection", "building")


@admin.register(SelectionPlace)
class SelectionPlaceAdmin(admin.ModelAdmin):
    """Konfiguracja panelu administracyjnego dla powiązań selekcji z miejscami POI.

    Django admin configuration for selection-to-place link records.
    """

    list_display = ("id", "selection", "place")
