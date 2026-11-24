import pytest
from pydantic import ValidationError

from mcp_server.schemas import AreaCalculationResult, SelectionSummary


def test_health_endpoint(client) -> None:
    """Sprawdza poprawność odpowiedzi endpointu /health/.

    Verify /health/ endpoint returns HTTP 200 and status ok.
    """
    response = client.get("/health/")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_me_requires_authentication(api_client) -> None:
    """Weryfikuje, że endpoint /api/accounts/me/ wymaga uwierzytelnienia.

    Verify /api/accounts/me/ rejects unauthenticated requests with 401.
    """
    response = api_client.get("/api/accounts/me/")
    assert response.status_code == 401


@pytest.mark.integration
def test_me_returns_authenticated_user(api_client, user) -> None:
    """Sprawdza odczyt profilu zalogowanego użytkownika przez /api/accounts/me/.

    Verify /api/accounts/me/ returns the authenticated user's profile.
    """
    api_client.force_authenticate(user=user)
    response = api_client.get("/api/accounts/me/")
    assert response.status_code == 200
    assert response.json()["username"] == "tester"


def test_selection_summary_validation() -> None:
    """Weryfikuje walidację schematu Pydantic SelectionSummary.

    Verify Pydantic validation rules for SelectionSummary.
    """
    summary = SelectionSummary(selection_id=1, total_count=12, categories={"residential": 10})
    assert summary.total_count == 12

    with pytest.raises(ValidationError):
        SelectionSummary(selection_id=1, total_count=-1)


def test_area_calculation_result_validation() -> None:
    """Weryfikuje walidację schematu Pydantic AreaCalculationResult.

    Verify Pydantic validation rules for AreaCalculationResult.
    """
    result = AreaCalculationResult(area_id=1, area_m2=2500.0, area_ha=0.25)
    assert result.area_ha == 0.25
