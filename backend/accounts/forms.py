from django.contrib.auth import password_validation
from django.contrib.auth.forms import UserCreationForm
from django.core.exceptions import ValidationError


class SoftPasswordUserCreationForm(UserCreationForm):
    """Formularz rejestracji zbierający ostrzeżenia o słabym haśle bez blokowania rejestracji.

    User creation form that collects weak-password warnings without blocking signup.
    """

    def __init__(self, *args, **kwargs):
        """Inicjalizuje formularz rejestracji z pustą listą ostrzeżeń o haśle.

        Initialize the registration form with an empty list of password warnings.
        """
        super().__init__(*args, **kwargs)
        self.password_warnings: list[str] = []

    def validate_password_for_user(self, user, password_field_name="password2"):
        """Waliduje siłę hasła i zapisuje ewentualne ostrzeżenia bez przerywania rejestracji.

        Validate password strength and record warnings without rejecting registration.
        """
        password = self.cleaned_data.get(password_field_name)
        if not password:
            self.password_warnings = []
            return
        try:
            password_validation.validate_password(password, user)
            self.password_warnings = []
        except ValidationError as error:
            self.password_warnings = list(error.messages)
