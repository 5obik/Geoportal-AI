from django.apps import AppConfig


class GisConfig(AppConfig):
    """Konfiguracja aplikacji geodata zarządzającej danymi BDOT10k, PRG i obszarami.

    Configuration for the geodata app managing BDOT10k, PRG, and user areas.
    """

    default_auto_field = "django.db.models.BigAutoField"
    name = "gis"
    label = "geodata"
