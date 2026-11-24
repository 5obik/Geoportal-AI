from types import SimpleNamespace

import pytest
from django.contrib.auth import get_user_model

from accounts.forms import SoftPasswordUserCreationForm


def test_validate_password_for_user_records_warnings_without_blocking() -> None:
    """Sprawdza zbieranie ostrzeżeń o słabym haśle bez blokowania walidacji.

    Verify that weak-password warnings are recorded without blocking validation.
    """
    form = SoftPasswordUserCreationForm()
    form.cleaned_data = {"password2": "1234"}
    form.validate_password_for_user(SimpleNamespace(username="jan"))
    assert len(form.password_warnings) >= 1
    assert "password2" not in form.errors

    form.cleaned_data = {"password2": "BezpieczneHaslo!2026#"}
    form.validate_password_for_user(SimpleNamespace(username="jan"))
    assert form.password_warnings == []
    assert "password2" not in form.errors


@pytest.mark.integration
def test_soft_password_form_allows_simple_password_with_warnings(db) -> None:
    """Sprawdza akceptację prostego hasła wraz z ostrzeżeniami w formularzu rejestracji.

    Verify that the signup form accepts a simple password while collecting warnings.
    """
    form = SoftPasswordUserCreationForm(
        data={
            "username": "simple_user_unit",
            "password1": "1234",
            "password2": "1234",
        }
    )
    assert form.is_valid(), form.errors
    assert len(form.password_warnings) >= 1


@pytest.mark.integration
def test_soft_password_form_still_rejects_mismatched_passwords(db) -> None:
    """Sprawdza odrzucenie niezgodnych haseł w formularzu rejestracji.

    Verify that mismatched passwords are still rejected by the signup form.
    """
    form = SoftPasswordUserCreationForm(
        data={
            "username": "mismatch_user_unit",
            "password1": "1234",
            "password2": "4321",
        }
    )
    assert not form.is_valid()
    assert "password2" in form.errors


@pytest.mark.integration
def test_soft_password_form_has_no_warnings_for_strong_password(db) -> None:
    """Sprawdza brak ostrzeżeń przy użyciu silnego hasła.

    Verify that strong passwords produce zero validation warnings.
    """
    form = SoftPasswordUserCreationForm(
        data={
            "username": "strong_user_unit",
            "password1": "BezpieczneHaslo!2026#",
            "password2": "BezpieczneHaslo!2026#",
        }
    )
    assert form.is_valid(), form.errors
    assert form.password_warnings == []


@pytest.mark.integration
def test_register_view_creates_user_with_simple_password_and_warns(client, db) -> None:
    """Sprawdza rejestrację przez widok webowy z prostym hasłem i wyświetleniem ostrzeżenia.

    Verify web registration creates a user with a simple password and displays a warning.
    """
    resp = client.post(
        "/accounts/register/",
        data={
            "username": "nowy_prosty",
            "password1": "1234",
            "password2": "1234",
        },
        follow=True,
    )
    assert resp.status_code == 200
    user_model = get_user_model()
    assert user_model.objects.filter(username="nowy_prosty").exists()
    content = resp.content.decode("utf-8")
    assert "hasło jest proste" in content


def test_session_settings_configured_for_ten_minutes() -> None:
    """Weryfikuje konfigurację 10-minutowej sesji w ustawieniach Django.

    Verify that Django session settings are configured for a 10-minute lifetime.
    """
    from django.conf import settings

    assert settings.SESSION_COOKIE_AGE == 600
    assert settings.SESSION_SAVE_EVERY_REQUEST is True
    assert settings.SESSION_EXPIRE_AT_BROWSER_CLOSE is False


@pytest.mark.integration
def test_login_sets_ten_minute_session_and_expired_session_redirects(client, db) -> None:
    """Sprawdza wygasanie sesji po 10 minutach i przekierowanie na ekran logowania.

    Verify 10-minute session expiry upon login and redirect after expiration.
    """
    from datetime import timedelta

    from django.contrib.sessions.models import Session
    from django.utils import timezone

    user_model = get_user_model()
    user_model.objects.create_user(username="session_user", password="password-123")

    resp = client.post(
        "/accounts/login/",
        data={"username": "session_user", "password": "password-123"},
    )
    assert resp.status_code == 302
    assert resp.cookies["sessionid"]["max-age"] == 600

    session_key = resp.cookies["sessionid"].value
    session = Session.objects.get(session_key=session_key)
    delta = session.expire_date - timezone.now()
    assert 580 <= delta.total_seconds() <= 605

    session.expire_date = timezone.now() - timedelta(seconds=1)
    session.save()

    expired_resp = client.get("/")
    assert expired_resp.status_code == 302
    assert "/accounts/login/" in expired_resp.url


def _seed_user_workspace(username: str):
    """Tworzy użytkownika testowego wraz z obszarem, selekcją, czatem i logiem MCP.

    Seed a test user along with an area, selection, chat thread, and MCP audit log.
    """
    from django.contrib.gis.geos import MultiPolygon, Polygon

    from chat.models import ChatMessage, Conversation, ToolExecutionLog
    from gis.models import AnalysisSelection, Building, SelectionBuilding, UserArea

    user_model = get_user_model()
    user = user_model.objects.create_user(username=username, password="password-123")
    poly = Polygon.from_bbox((21.00, 52.22, 21.02, 52.24))
    poly.srid = 4326
    area = UserArea.objects.create(owner=user, name=f"Obszar {username}", geom=poly, area_m2=1000.0)
    building = Building.objects.create(
        lokalny_id=f"bdot-{username}",
        building_type="budynek wielorodzinny",
        geom=MultiPolygon(Polygon.from_bbox((21.005, 52.225, 21.006, 52.226)), srid=4326),
    )
    selection = AnalysisSelection.objects.create(
        owner=user,
        area=area,
        feature_count=1,
        summary_json={"budynek wielorodzinny": 1},
    )
    SelectionBuilding.objects.create(selection=selection, building=building)
    conv = Conversation.objects.create(owner=user, area=area, title="Test")
    ChatMessage.objects.create(
        conversation=conv,
        selection=selection,
        role=ChatMessage.Role.USER,
        content="Hej",
    )
    ToolExecutionLog.objects.create(
        owner=user,
        conversation=conv,
        tool_name="count_features",
        status=ToolExecutionLog.Status.SUCCESS,
    )
    return user, building


@pytest.mark.integration
def test_delete_account_view_and_api_cascade_all_user_data(client, api_client, db) -> None:
    """Weryfikuje kaskadowe usunięcie wszystkich danych przy usunięciu konta przez UI i API.

    Verify cascading deletion of all user-owned data via both web view and API.
    """
    from chat.models import ChatMessage, Conversation, ToolExecutionLog
    from gis.models import AnalysisSelection, Building, SelectionBuilding, UserArea

    victim, victim_building = _seed_user_workspace("victim_user")
    keeper, keeper_building = _seed_user_workspace("keeper_user")

    client.force_login(victim)
    resp = client.post("/accounts/delete/", follow=True)
    assert resp.status_code == 200
    assert "zostały usunięte" in resp.content.decode("utf-8")

    user_model = get_user_model()
    assert not user_model.objects.filter(id=victim.id).exists()
    assert UserArea.objects.filter(owner_id=victim.id).count() == 0
    assert AnalysisSelection.objects.filter(owner_id=victim.id).count() == 0
    assert SelectionBuilding.objects.filter(building=victim_building).count() == 0
    assert Conversation.objects.filter(owner_id=victim.id).count() == 0
    assert ChatMessage.objects.filter(conversation__owner_id=victim.id).count() == 0
    assert ToolExecutionLog.objects.filter(owner_id=victim.id).count() == 0

    # Dane innego użytkownika oraz wspólne budynki BDOT pozostają nienaruszone
    assert user_model.objects.filter(id=keeper.id).exists()
    assert UserArea.objects.filter(owner=keeper).count() == 1
    assert Conversation.objects.filter(owner=keeper).count() == 1
    assert Building.objects.filter(id__in=[victim_building.id, keeper_building.id]).count() == 2

    # Usunięcie przez API DELETE /api/accounts/me/
    api_client.force_authenticate(user=keeper)
    del_resp = api_client.delete("/api/accounts/me/")
    assert del_resp.status_code == 204
    assert not user_model.objects.filter(id=keeper.id).exists()
    assert UserArea.objects.count() == 0
    assert AnalysisSelection.objects.count() == 0
    assert SelectionBuilding.objects.count() == 0
    assert Conversation.objects.count() == 0
    assert ChatMessage.objects.count() == 0
    assert ToolExecutionLog.objects.count() == 0


@pytest.mark.integration
def test_postgres_sql_user_delete_cascades_all_related_rows(transactional_db) -> None:
    """Weryfikuje kaskady kluczy obcych w PostgreSQL przy usunięciu rekordu auth_user przez SQL.

    Verify PostgreSQL foreign-key cascades when deleting an auth_user row directly via SQL.
    """
    from django.db import connection

    from chat.models import ChatMessage, Conversation, ToolExecutionLog
    from gis.models import AnalysisSelection, Building, SelectionBuilding, UserArea

    sql_user, sql_building = _seed_user_workspace("sql_cascade_user")
    with connection.cursor() as cursor:
        cursor.execute("DELETE FROM auth_user WHERE id = %s", [sql_user.id])

    assert not get_user_model().objects.filter(id=sql_user.id).exists()
    assert UserArea.objects.count() == 0
    assert AnalysisSelection.objects.count() == 0
    assert SelectionBuilding.objects.count() == 0
    assert Conversation.objects.count() == 0
    assert ChatMessage.objects.count() == 0
    assert ToolExecutionLog.objects.count() == 0
    assert Building.objects.filter(id=sql_building.id).exists()
