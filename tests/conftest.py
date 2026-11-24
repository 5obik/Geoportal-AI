import pytest
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient


@pytest.fixture
def api_client() -> APIClient:
    """Zwraca instancję klienta testowego DRF APIClient.

    Return a DRF APIClient instance.
    """
    return APIClient()


@pytest.fixture
def user(db):
    """Tworzy standardowego użytkownika testowego na potrzeby testów integracyjnych.

    Create a standard test user for integration tests.
    """
    user_model = get_user_model()
    return user_model.objects.create_user(
        username="tester",
        email="tester@example.com",
        password="test-password-123",
    )
