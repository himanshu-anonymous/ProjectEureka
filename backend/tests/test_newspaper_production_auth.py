"""Regression checks for the shared JWT entrypoint exposed to newspaper clients."""

import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from fastapi.security import HTTPAuthorizationCredentials
from fastapi import HTTPException
from jose import jwt

from eureka.api import auth, main
from eureka.core.config import Settings


@pytest.mark.parametrize("environment", ["production", "prod", "staging", "unknown"])
def test_development_token_endpoint_is_unavailable_outside_development(monkeypatch, environment):
    monkeypatch.setattr(main.settings, "ENVIRONMENT", environment)
    monkeypatch.setattr(main.settings, "ALLOW_DEV_TOKEN_MINT", True)
    response = TestClient(main.app).post("/api/v1/auth/token", json={
        "username": "unauthenticated", "role": "DG State Admin",
    })
    assert response.status_code == 404
    assert "access_token" not in response.json()


@pytest.mark.parametrize("enabled", [False, True])
def test_development_token_endpoint_requires_opt_in(monkeypatch, enabled):
    monkeypatch.setattr(main.settings, "ENVIRONMENT", "development")
    monkeypatch.setattr(main.settings, "ALLOW_DEV_TOKEN_MINT", enabled)
    monkeypatch.setattr(main.settings, "ENABLE_DEV_TOKEN_ENDPOINT", False)
    response = TestClient(main.app).post("/api/v1/auth/token", json={
        "username": "local-test-only", "role": "DG State Admin",
    })
    assert response.status_code == (200 if enabled else 404)
    assert bool(response.json().get("access_token")) == enabled


@pytest.mark.parametrize("expiration", [None, datetime.now(timezone.utc) - timedelta(minutes=1)])
def test_backend_jwt_requires_valid_expiration(expiration):
    claims = {"sub": "test-officer", "role": "DG State Admin"}
    if expiration is not None:
        claims["exp"] = expiration
    token = jwt.encode(claims, auth.settings.JWT_SECRET_KEY, algorithm=auth.settings.JWT_ALGORITHM)
    with pytest.raises(HTTPException) as exc:
        auth.get_current_user(HTTPAuthorizationCredentials(scheme="Bearer", credentials=token))
    assert exc.value.status_code == 401


@pytest.mark.parametrize("key", ["short", Settings.model_fields["JWT_SECRET_KEY"].default])
def test_production_newspaper_refuses_insecure_signing_key(key):
    env = dict(os.environ, ENVIRONMENT="production", NEWSPAPER_PIPELINE_ENABLED="true",
               DATABASE_URL="postgresql://test:test@127.0.0.1:5433/eureka_migration_disposable",
               ALLOW_SQLITE_FALLBACK="false", JWT_SECRET_KEY=key)
    result = subprocess.run([sys.executable, "-c", "import eureka.api.main"], env=env,
                            capture_output=True, text=True, timeout=60)
    assert result.returncode != 0
    assert "JWT_SECRET_KEY must be a non-default secret" in result.stderr


def test_production_cors_allows_only_configured_browser_origins():
    env = dict(os.environ, ENVIRONMENT="production", NEWSPAPER_PIPELINE_ENABLED="true",
               DATABASE_URL="postgresql://test:test@127.0.0.1:5433/eureka_migration_disposable",
               ALLOW_SQLITE_FALLBACK="false", JWT_SECRET_KEY="acceptance-only-signing-key-for-test",
               CORS_ALLOWED_ORIGINS="https://trusted.example")
    code = """
from fastapi.testclient import TestClient
from eureka.api.main import app
client = TestClient(app)
for origin, status in [('https://trusted.example', 200), ('https://untrusted.example', 400)]:
    response = client.options('/api/v1/newspaper/publications', headers={
        'Origin': origin, 'Access-Control-Request-Method': 'GET',
        'Access-Control-Request-Headers': 'Authorization',
    })
    assert response.status_code == status
    assert response.headers.get('access-control-allow-origin') == (origin if status == 200 else None)
"""
    subprocess.run([sys.executable, "-c", code], env=env, check=True, timeout=60)
