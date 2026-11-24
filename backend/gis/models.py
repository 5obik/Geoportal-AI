from django.conf import settings
from django.contrib.gis.db import models
from django.utils import timezone

from gis.bdot_helpers import format_address

# from django.db import models

# Create your models here.


class OTObiektTopograficzny(models.Model):
    """Abstrakcyjna klasa bazowa schematu aplikacyjnego BDOT10k (Dz.U. 2021 poz. 1412).

    Abstract base model implementing BDOT10k OT_ObiektTopograficzny (Dz.U. 2021 poz. 1412).
    """

    lokalny_id = models.CharField(max_length=64, blank=True, default="", db_index=True)
    przestrzen_nazw = models.CharField(max_length=100, blank=True, default="")
    wersja = models.DateTimeField(null=True, blank=True)
    poczatek_wersji_obiektu = models.DateTimeField(null=True, blank=True)
    koniec_wersji_obiektu = models.DateTimeField(null=True, blank=True)
    oznaczenie_zmiany = models.CharField(max_length=100, blank=True, default="")
    zrodlo_danych = models.CharField(max_length=40, blank=True, default="")
    kategoria_istnienia = models.CharField(max_length=40, blank=True, default="")
    uwagi = models.TextField(blank=True, default="")
    informacja_dodatkowa = models.TextField(blank=True, default="")
    kod_karto10k = models.CharField(max_length=20, blank=True, default="")
    kod_karto250k = models.CharField(max_length=20, blank=True, default="")
    skrot_kartograficzny = models.CharField(max_length=32, blank=True, default="")
    teryt = models.CharField(max_length=10, blank=True, default="")
    imported_at = models.DateTimeField(default=timezone.now)

    class Meta:
        abstract = True


class AdminArea(OTObiektTopograficzny):
    """Jednostka podziału terytorialnego BDOT10k (warstwa OT_ADJA_A, opcjonalna).

    Administrative boundary polygon from BDOT10k (layer OT_ADJA_A, optional).
    """

    rodzaj = models.CharField(max_length=60, blank=True, default="")
    name = models.CharField(max_length=100, blank=True, default="")
    admin_level = models.SmallIntegerField(null=True, blank=True, db_index=True)
    geom = models.MultiPolygonField(srid=4326)

    class Meta:
        db_table = "gis_admin_area"
        indexes = [
            models.Index(fields=["admin_level", "name"]),
            models.Index(fields=["teryt"]),
        ]

    def __str__(self) -> str:
        """Zwraca czytelną etykietę jednostki administracyjnej.

        Return a human-readable label for the administrative area.
        """
        return f"{self.name or self.teryt or self.lokalny_id} (level={self.admin_level})"


class Building(OTObiektTopograficzny):
    """Obrys budynku BDOT10k (warstwa OT_BUBD_A) zapisany w układzie WGS84.

    BDOT10k building footprint (layer OT_BUBD_A) stored in WGS84.
    """

    idegib = models.CharField(max_length=64, blank=True, default="", db_index=True)
    kod_kst = models.CharField(max_length=16, blank=True, default="")
    funkcja_ogolna = models.CharField(max_length=100, blank=True, default="", db_index=True)
    building_type = models.CharField(max_length=100, blank=True, default="", db_index=True)
    funkcja_szczegolowa = models.CharField(max_length=255, blank=True, default="")
    name = models.CharField(max_length=100, blank=True, default="")
    levels = models.SmallIntegerField(null=True, blank=True)
    tags = models.JSONField(default=dict, blank=True)
    geom = models.MultiPolygonField(srid=4326)

    class Meta:
        db_table = "gis_building"
        indexes = [
            models.Index(fields=["building_type"]),
            models.Index(fields=["funkcja_ogolna"]),
            models.Index(fields=["idegib"]),
            models.Index(fields=["lokalny_id"]),
        ]

    def __str__(self) -> str:
        """Zwraca nazwę lub funkcję budynku wraz z identyfikatorem.

        Return the building name or type along with its identifier.
        """
        label = self.name or self.informacja_dodatkowa or self.building_type or "budynek"
        return f"{label} ({self.idegib or self.lokalny_id or self.pk})"


class AddressPoint(models.Model):
    """Punkt adresowy z Państwowego Rejestru Granic (PRG) powiązany z budynkiem BDOT10k.

    PRG address point spatially linked to a BDOT10k building.
    """

    id_iip = models.CharField(max_length=128, blank=True, default="", db_index=True)
    ulica = models.CharField(max_length=120, blank=True, default="", db_index=True)
    numer = models.CharField(max_length=32, blank=True, default="")
    kod_pocztowy = models.CharField(max_length=16, blank=True, default="")
    miejscowosc = models.CharField(max_length=80, blank=True, default="")
    gmina = models.CharField(max_length=80, blank=True, default="")
    teryt_gmi = models.CharField(max_length=16, blank=True, default="")
    id_ulic = models.CharField(max_length=16, blank=True, default="", db_index=True)
    id_simc = models.CharField(max_length=16, blank=True, default="")
    data_nad = models.CharField(max_length=20, blank=True, default="")
    building = models.ForeignKey(
        Building,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="address_points",
    )
    geom = models.PointField(srid=4326)
    imported_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "gis_address_point"
        indexes = [
            models.Index(fields=["ulica", "numer"]),
        ]

    @property
    def formatted_address(self) -> str:
        """Zwraca pełny adres sformatowany z ulicy, numeru, kodu pocztowego i miejscowości.

        Return the full formatted address from street, number, postcode, and city.
        """
        return format_address(self.ulica, self.numer, self.kod_pocztowy, self.miejscowosc)

    def __str__(self) -> str:
        """Zwraca sformatowany adres lub identyfikator punktu adresowego.

        Return the formatted address or fallback PRG identifier.
        """
        return self.formatted_address or self.id_iip or f"AddressPoint #{self.pk}"


class Place(OTObiektTopograficzny):
    """Wybrane obiekty miejsc i POI z BDOT10k (komunikacja, parki, pomniki, zabytki).

    Selected BDOT10k places and POI features (transport, parks, monuments, heritage).
    """

    source_layer = models.CharField(max_length=20, db_index=True)
    category = models.CharField(max_length=40, db_index=True)
    rodzaj = models.CharField(max_length=100, blank=True, default="", db_index=True)
    name = models.CharField(max_length=255, blank=True, default="")
    geom = models.GeometryField(srid=4326)

    class Meta:
        db_table = "gis_place"
        indexes = [
            models.Index(fields=["category", "rodzaj"]),
            models.Index(fields=["source_layer"]),
        ]

    def __str__(self) -> str:
        """Zwraca nazwę lub rodzaj miejsca wraz z nazwą warstwy źródłowej.

        Return the place name or type alongside its source BDOT10k layer.
        """
        label = self.name or self.informacja_dodatkowa or self.rodzaj or self.source_layer
        return f"{label} ({self.source_layer})"


class UserArea(models.Model):
    """Prywatny obszar (poligon) narysowany przez użytkownika na mapie.

    Private polygon area drawn and saved by a user on the map.
    """

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="user_areas",
    )
    name = models.CharField(max_length=120)
    description = models.TextField(blank=True, default="")
    geom = models.PolygonField(srid=4326)
    area_m2 = models.FloatField(default=0.0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = "gis_user_area"
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["owner", "-created_at"]),
        ]

    def __str__(self) -> str:
        """Zwraca nazwę obszaru oraz identyfikator właściciela.

        Return the area name together with its owner ID.
        """
        return f"{self.name} (owner={self.owner_id})"


class AnalysisSelection(models.Model):
    """Zapisany wynik selekcji przestrzennej w ramach obszaru użytkownika.

    Persisted spatial selection result scoped to a user's area.
    """

    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="analysis_selections",
    )
    area = models.ForeignKey(
        UserArea,
        on_delete=models.CASCADE,
        related_name="selections",
    )
    layer_name = models.CharField(max_length=40, default="buildings")
    operation = models.CharField(max_length=60, default="select_by_polygon")
    filters_json = models.JSONField(default=dict, blank=True)
    feature_count = models.PositiveIntegerField(default=0)
    summary_json = models.JSONField(default=dict, blank=True)
    buildings = models.ManyToManyField(
        Building,
        through="SelectionBuilding",
        related_name="selections",
    )
    places = models.ManyToManyField(
        Place,
        through="SelectionPlace",
        related_name="selections",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "gis_analysis_selection"
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["owner", "-created_at"]),
        ]

    def __str__(self) -> str:
        """Zwraca skrócony opis selekcji z nazwą warstwy i liczbą obiektów.

        Return a concise selection summary with layer name and feature count.
        """
        return f"Selection #{self.pk} ({self.layer_name}: {self.feature_count})"


class SelectionBuilding(models.Model):
    """Tabela łącząca selekcję przestrzenną z dopasowanymi budynkami.

    Through-table linking an analysis selection to matched buildings.
    """

    selection = models.ForeignKey(AnalysisSelection, on_delete=models.CASCADE)
    building = models.ForeignKey(Building, on_delete=models.CASCADE)

    class Meta:
        db_table = "gis_selection_building"
        constraints = [
            models.UniqueConstraint(
                fields=["selection", "building"],
                name="uniq_selection_building",
            )
        ]


class SelectionPlace(models.Model):
    """Tabela łącząca selekcję przestrzenną z dopasowanymi miejscami POI BDOT10k.

    Through-table linking an analysis selection to matched BDOT10k places.
    """

    selection = models.ForeignKey(AnalysisSelection, on_delete=models.CASCADE)
    place = models.ForeignKey(Place, on_delete=models.CASCADE)

    class Meta:
        db_table = "gis_selection_place"
        constraints = [
            models.UniqueConstraint(
                fields=["selection", "place"],
                name="uniq_selection_place",
            )
        ]
