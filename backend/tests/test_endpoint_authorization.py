"""Every API route needs a signed-in user unless it is listed here, and scope holds after sign-in."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from eureka.api.auth import create_access_token, get_current_user
from eureka.api.main import app
from eureka.api.routers import alerts_router, hermes_router, transcription_router, webauthn_router
from eureka.models.entities import WebAuthnCredential
from eureka.models.enums import UserRole
from eureka.models.orm import User

WEBAUTHN = "/api/v1/auth/webauthn"
PUBLIC_ROUTES = {
    "/api/v1/health",
    "/api/v1/hermes/health",
    "/api/v1/auth/token",
    f"{WEBAUTHN}/login-options",
    f"{WEBAUTHN}/verify-login",
}


def bearer(username="officer", role=UserRole.DG_STATE_ADMIN, **claims):
    return {"Authorization": f"Bearer {create_access_token(username=username, role=role, **claims)}"}


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture
def db(monkeypatch):
    engine = create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False})
    for model in (User, WebAuthnCredential):
        model.__table__.create(engine)
    with Session(engine) as session:
        app.dependency_overrides[webauthn_router.get_db] = lambda: session
        yield session
        app.dependency_overrides.pop(webauthn_router.get_db)


def _requires_user(dependant):
    return dependant.call is get_current_user or any(_requires_user(d) for d in dependant.dependencies)


def test_no_route_is_public_by_accident():
    public = {
        route.path
        for route in app.routes
        if isinstance(route, APIRoute) and not _requires_user(route.dependant)
    }
    assert public - {"/", "/health"} <= PUBLIC_ROUTES


def _credential(db, user_id, **fields):
    fields = {"registered_signed_in": True, **fields}
    db.add(WebAuthnCredential(user_id=user_id, credential_id="cred", public_key="AAAA", sign_count=0, **fields))
    db.commit()


def _sign_in(client, monkeypatch, username):
    monkeypatch.setattr(
        webauthn_router, "verify_authentication_response", lambda **kwargs: SimpleNamespace(new_sign_count=1)
    )
    token = webauthn_router.make_challenge_token(b"challenge", username, "authentication")
    return client.post(f"{WEBAUTHN}/verify-login", json={"credential": {"id": "cred"}, "challenge_token": token})


def test_biometric_sign_in_never_guesses_a_role(client, db, monkeypatch):
    _credential(db, "anyone")
    response = _sign_in(client, monkeypatch, "anyone")
    assert response.status_code == 403
    assert "access_token" not in response.json()


@pytest.mark.parametrize("flags", [{"is_active": False}, {"is_placeholder": True}])
def test_biometric_sign_in_refuses_disabled_accounts(client, db, monkeypatch, flags):
    db.add(User(username="asha", full_name_en="Asha", role="ROLE_STATE_ADMIN", **flags))
    _credential(db, "asha")
    assert _sign_in(client, monkeypatch, "asha").status_code == 403


def test_biometric_sign_in_uses_the_stored_role(client, db, monkeypatch):
    db.add(User(username="dg_admin", full_name_en="Asha", role="ROLE_DISTRICT_COLLECTOR", district_code="MH-25"))
    _credential(db, "dg_admin")
    user = _sign_in(client, monkeypatch, "dg_admin").json()["user"]
    assert (user["role"], user["district_code"]) == (UserRole.DISTRICT_COLLECTOR.value, "MH-25")


def test_passkeys_registered_without_sign_in_are_refused(client, db, monkeypatch):
    db.add(User(username="asha", full_name_en="Asha", role="ROLE_STATE_ADMIN"))
    _credential(db, "asha", registered_signed_in=False)
    assert _sign_in(client, monkeypatch, "asha").status_code == 403
    options = client.post(f"{WEBAUTHN}/login-options", json={"username": "asha"}).json()
    assert options["has_registered_credentials"] is False


def test_biometric_challenge_only_works_for_its_own_account(client, db, monkeypatch):
    _credential(db, "someone_else")
    assert _sign_in(client, monkeypatch, "asha").status_code == 404


def _register(client, monkeypatch, challenge_user, signed_in_as):
    monkeypatch.setattr(
        webauthn_router,
        "verify_registration_response",
        lambda **kwargs: SimpleNamespace(credential_id=b"new", credential_public_key=b"key", sign_count=0),
    )
    token = webauthn_router.make_challenge_token(b"challenge", challenge_user, "registration")
    return client.post(
        f"{WEBAUTHN}/verify-registration",
        json={"credential": {}, "challenge_token": token},
        headers=bearer(signed_in_as),
    )


def test_registration_is_bound_to_the_signed_in_user(client, db, monkeypatch):
    options = client.post(
        f"{WEBAUTHN}/register-options", json={"username": "dg_admin"}, headers=bearer("asha")
    ).json()
    assert options["options"]["user"]["name"] == "asha"
    assert _register(client, monkeypatch, "dg_admin", "asha").status_code == 403
    assert _register(client, monkeypatch, "asha", "asha").status_code == 200
    assert _register(client, monkeypatch, "ravi", "ravi").status_code == 409


def test_authenticators_of_other_users_are_hidden(client, db):
    _credential(db, "asha")
    assert client.get(f"{WEBAUTHN}/credentials?username=asha", headers=bearer("ravi")).json()["total"] == 0
    assert client.delete(f"{WEBAUTHN}/credentials/cred", headers=bearer("ravi")).status_code == 404
    assert client.delete(f"{WEBAUTHN}/credentials/cred", headers=bearer("asha")).status_code == 200


@pytest.fixture
def orchestrator(monkeypatch):
    fake = MagicMock()
    fake.run_task.side_effect = lambda prompt, context: {
        "context": context,
        "tool_result": {
            "statewide_overview": {"top_performing_district": "Pune"},
            "districts": [{"district_code": "MH-07"}, {"district_code": "MH-25"}],
        },
    }
    monkeypatch.setattr(hermes_router, "get_hermes_orchestrator", lambda: fake)
    return fake


@pytest.mark.parametrize("body", [{"district_code": "MH-07"}, {"context": {"district_code": "MH-07"}}])
def test_hermes_task_cannot_target_another_district(client, orchestrator, body):
    headers = bearer(role=UserRole.DIO_DESK, district_code="MH-25")
    response = client.post("/api/v1/hermes/execute", json={"task": "stage draft", **body}, headers=headers)
    assert response.status_code == 403
    orchestrator.run_task.assert_not_called()


def test_hermes_task_defaults_to_the_callers_district(client, orchestrator):
    headers = bearer(role=UserRole.DIO_DESK, district_code="MH-25")
    body = client.post("/api/v1/hermes/execute", json={"task": "scores"}, headers=headers).json()
    assert body["context"]["district_code"] == "MH-25"
    assert body["tool_result"]["districts"] == [{"district_code": "MH-25"}]
    assert "statewide_overview" not in body["tool_result"]


def test_hermes_task_needs_a_district_from_a_division_head(client, orchestrator):
    headers = bearer(role=UserRole.DIVISION_HEAD, division="Pune")
    assert client.post("/api/v1/hermes/execute", json={"task": "stage draft"}, headers=headers).status_code == 422


@pytest.mark.parametrize("role, event_district, status", [
    (UserRole.DIO_DESK, "MH-25", 403),
    (UserRole.DISTRICT_COLLECTOR, "MH-07", 404),
    (UserRole.DISTRICT_COLLECTOR, None, 404),
    (UserRole.DISTRICT_COLLECTOR, "MH-25", 200),
])
def test_graph_sync_needs_an_event_of_the_callers_district(
    client, orchestrator, monkeypatch, role, event_district, status
):
    session = MagicMock()
    session.get.return_value = event_district and SimpleNamespace(district_code=event_district)
    context = MagicMock()
    context.__enter__.return_value = session
    monkeypatch.setattr(hermes_router, "sync_db_context", lambda: context)
    body = {"task": "sync graph", "context": {"event_id": "6f1c1d9e-7a53-4a37-8a4e-1f8f3c0a2b11", "claim_text": "x"}}
    headers = bearer(role=role, district_code="MH-25")
    assert client.post("/api/v1/hermes/execute", json=body, headers=headers).status_code == status


def test_agent_text_about_another_district_is_withheld(client, orchestrator):
    orchestrator.run_task.side_effect = lambda prompt, context: {"agent_response": "Pune has 4 open tickets."}
    headers = bearer(role=UserRole.DISTRICT_COLLECTOR, district_code="MH-21")
    body = client.post("/api/v1/hermes/execute", json={"task": "scores"}, headers=headers).json()
    assert body["agent_response"] is None


def test_dossiers_are_labelled_as_samples(client):
    body = client.get("/api/v1/hermes/dossiers/1", headers=bearer()).json()
    assert (body["source_status"], body["is_live_data"]) == ("demo", False)


def test_district_scores_are_scoped(client, monkeypatch):
    rows = {"districts": [{"district_code": "MH-07"}, {"district_code": "MH-25"}], "total_districts": 2}
    monkeypatch.setattr(hermes_router, "tool_query_all_36_districts", lambda **kwargs: dict(rows))
    path = "/api/v1/hermes/districts"
    assert client.get(path, headers=bearer()).json()["total_districts"] == 2
    scoped = client.get(path, headers=bearer(role=UserRole.DISTRICT_COLLECTOR, district_code="MH-25")).json()
    assert scoped == {"districts": [{"district_code": "MH-25"}], "total_districts": 1}


@pytest.mark.parametrize("division,count", [("Konkan", 7), ("Pune", 5), ("Chhatrapati Sambhajinagar", 8)])
def test_division_heads_see_their_whole_division(division, count):
    user = SimpleNamespace(role=UserRole.DIVISION_HEAD, division=division, district_code=None)
    assert len(alerts_router._resolve_scoped_districts(user, None)) == count
    assert len(hermes_router._allowed_district_codes(user)) == count


@pytest.mark.parametrize("provider,saved", [("demo", False), ("gemini_fallback_demo", False), ("gemini", True)])
def test_demo_transcripts_are_not_saved_as_evidence(client, monkeypatch, provider, saved):
    segment = {
        "start_time": 0.0, "end_time": 12.0, "text": "text", "language": "mr", "provider": provider, "model": "m",
    }
    monkeypatch.setattr(
        transcription_router,
        "get_transcription_provider",
        lambda: SimpleNamespace(transcribe_chunk=AsyncMock(return_value=segment)),
    )
    session = MagicMock()
    app.dependency_overrides[transcription_router.get_db] = lambda: session
    try:
        body = client.post("/api/v1/transcription/chunk", json={}, headers=bearer()).json()
    finally:
        app.dependency_overrides.pop(transcription_router.get_db)
    assert session.add.called is saved
    assert (body["segment_id"] is not None) is saved


@pytest.mark.parametrize("name", ["../../.env.csv", "/etc/data.csv", "C:\\data.csv", "passwd"])
def test_csv_import_only_accepts_plain_seed_names(client, name):
    response = client.post("/api/v1/quad/import/csv", json={"csv_file": name}, headers=bearer())
    assert response.status_code == 422
