from django.apps import AppConfig


class AccountsConfig(AppConfig):
    """Konfiguracja aplikacji accounts obsługującej konta i sesje użytkowników.

    Configuration for the accounts application handling user accounts and sessions.
    """

    default_auto_field = "django.db.models.BigAutoField"
    name = "accounts"

    def ready(self) -> None:
        """Rejestruje sygnały aplikacji po załadowaniu rejestrów Django.

        Register application signals once Django app registries are ready.
        """
        import accounts.signals  # noqa: F401
