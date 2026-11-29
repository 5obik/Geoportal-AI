import json
from typing import Any

from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from gis.models import AnalysisSelection, UserArea
from gis.services import (
    InvalidGeometryError,
    create_user_area,
    parse_and_validate_polygon,
    update_user_area,
)


@extend_schema_field(
    {
        "type": "object",
        "required": ["type", "coordinates"],
        "properties": {
            "type": {"type": "string", "enum": ["Polygon"]},
            "coordinates": {
                "type": "array",
                "items": {
                    "type": "array",
                    "items": {
                        "type": "array",
                        "items": {"type": "number"},
                        "minItems": 2,
                    },
                },
            },
        },
        "example": {
            "type": "Polygon",
            "coordinates": [
                [
                    [21.038, 52.235],
                    [21.053, 52.235],
                    [21.053, 52.244],
                    [21.038, 52.244],
                    [21.038, 52.235],
                ]
            ],
        },
    }
)
class GeoJSONPolygonField(serializers.Field):
    """Pole DRF serializujące poligon GeoDjango do GeoJSON i walidujące dane wejściowe.

    Serialize GeoDjango Polygon to GeoJSON dict and validate incoming GeoJSON.
    """

    def to_representation(self, value: Any) -> dict[str, Any]:
        """Konwertuje geometrię GeoDjango na słownik GeoJSON.

        Convert a GeoDjango geometry into a GeoJSON dictionary.
        """
        return json.loads(value.geojson)

    def to_internal_value(self, data: Any) -> Any:
        """Waliduje wejściowy obiekt GeoJSON i zwraca poligon GEOS.

        Validate incoming GeoJSON payload and return a GEOS Polygon.
        """
        if not isinstance(data, (dict, str)):
            raise serializers.ValidationError("Geometria musi być obiektem GeoJSON.")
        try:
            return parse_and_validate_polygon(data)
        except InvalidGeometryError as exc:
            raise serializers.ValidationError(str(exc)) from exc


class UserAreaSerializer(serializers.ModelSerializer):
    """Serializator CRUD dla poligonów rysowanych przez użytkowników na mapie.

    CRUD serializer for user-drawn map polygons.
    """

    geometry = GeoJSONPolygonField(source="geom")
    area_ha = serializers.SerializerMethodField()

    class Meta:
        model = UserArea
        fields = (
            "id",
            "name",
            "description",
            "geometry",
            "area_m2",
            "area_ha",
            "created_at",
            "updated_at",
        )
        read_only_fields = ("id", "area_m2", "area_ha", "created_at", "updated_at")

    def get_area_ha(self, obj: UserArea) -> float:
        """Zwraca powierzchnię obszaru przeliczoną z metrów kwadratowych na hektary.

        Return the area size converted from square meters to hectares.
        """
        return round(obj.area_m2 / 10_000.0, 2)

    def create(self, validated_data: dict[str, Any]) -> UserArea:
        """Tworzy nowy obszar użytkownika z wyliczeniem powierzchni metrycznej.

        Create a new UserArea with calculated metric surface area.
        """
        return create_user_area(
            owner=self.context["request"].user,
            name=validated_data["name"],
            description=validated_data.get("description", ""),
            geometry=validated_data["geom"],
        )

    def update(self, instance: UserArea, validated_data: dict[str, Any]) -> UserArea:
        """Aktualizuje pola obszaru i przelicza powierzchnię po zmianie geometrii.

        Update UserArea attributes and recalculate area when geometry changes.
        """
        return update_user_area(
            instance,
            name=validated_data.get("name"),
            description=validated_data.get("description"),
            geometry=validated_data.get("geom"),
        )


class AnalysisSelectionSerializer(serializers.ModelSerializer):
    """Serializator tylko do odczytu dla zapisanych selekcji przestrzennych.

    Read-only serializer for spatial analysis selections.
    """

    class Meta:
        model = AnalysisSelection
        fields = (
            "id",
            "area",
            "layer_name",
            "operation",
            "filters_json",
            "feature_count",
            "summary_json",
            "created_at",
        )
        read_only_fields = fields
