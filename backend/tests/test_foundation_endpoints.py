"""Unit tests for Meeting Changes data foundation endpoints (Items 4, 5, 12)."""

from pathlib import Path
import pytest
from unittest.mock import patch
from fastapi.testclient import TestClient

from eureka.api.auth import create_access_token
from eureka.api.main import app
from eureka.models.enums import UserRole


@pytest.fixture(scope="module", autouse=True)
def ensure_foundation_test_data():
    """Ensure synthetic foundation tables are idempotently seeded in test environments."""
    from eureka.api.routers import foundation_router
    from eureka.core.config import get_settings
    from eureka.models.entities import Clipping, DistrictPosition, SchemeHoarding, TickerItem

    env = (get_settings().ENVIRONMENT or "").strip().lower()
    if env not in {"development", "dev", "test", "demo", "local"}:
        return
    try:
        engine, session_local = foundation_router.get_engine()
    except Exception:
        return

    with session_local() as session:
        pos_count = session.query(DistrictPosition).count()
        needs_seed = (
            pos_count == 0
            or session.query(TickerItem).count() == 0
            or session.query(SchemeHoarding).count() == 0
            or session.query(Clipping).count() == 0
        )

    if needs_seed:
        import importlib.util

        seeder_path = Path(__file__).resolve().parents[1] / "scripts" / "seed_demo_dashboard.py"
        spec = importlib.util.spec_from_file_location("eureka_backend_seed_demo_dashboard", seeder_path)
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        mod.seed_demo_data(force=pos_count > 0, engine=engine)


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture
def admin_token():
    return create_access_token(
        username="admin_state",
        role=UserRole.DG_STATE_ADMIN,
    )


@pytest.fixture
def thane_collector_token():
    return create_access_token(
        username="collector_thane",
        role=UserRole.DISTRICT_COLLECTOR,
        district_code="MH-04",
    )


@pytest.fixture
def pune_collector_token():
    return create_access_token(
        username="collector_pune",
        role=UserRole.DISTRICT_COLLECTOR,
        district_code="MH-07",
    )


def test_get_ticker_items(client):
    """Verify live news ticker items endpoint returns 12+ items with provenance."""
    res = client.get("/api/v1/ticker")
    assert res.status_code == 200
    data = res.json()
    assert data["status"] == "success"
    assert data["provenance"] == "synthetic"
    assert len(data["items"]) >= 12
    first = data["items"][0]
    assert "kind" in first
    assert "text_en" in first
    assert "text_mr" in first


def test_get_district_positions_as_admin(client, admin_token):
    """State admin can view all 10 positions for Thane (MH-04)."""
    headers = {"Authorization": f"Bearer {admin_token}"}
    res = client.get("/api/v1/districts/MH-04/positions", headers=headers)
    assert res.status_code == 200
    data = res.json()
    assert data["status"] == "success"
    assert data["district_code"] == "MH-04"
    assert data["total_positions"] == 10
    categories = [p["category"] for p in data["positions"]]
    assert "MINISTER" in categories
    assert "MP" in categories
    assert "MLA" in categories
    assert "COLLECTOR" in categories
    assert "SP" in categories
    assert "DIO" in categories
    assert all(p["provenance"] == "synthetic" for p in data["positions"])


def test_get_district_positions_collector_rbac_authorized(client, thane_collector_token):
    """Thane collector can access Thane positions."""
    headers = {"Authorization": f"Bearer {thane_collector_token}"}
    res = client.get("/api/v1/districts/MH-04/positions", headers=headers)
    assert res.status_code == 200
    data = res.json()
    assert data["district_code"] == "MH-04"


def test_get_district_positions_collector_rbac_forbidden(client, pune_collector_token):
    """Pune collector accessing Thane positions must receive 403 Forbidden."""
    headers = {"Authorization": f"Bearer {pune_collector_token}"}
    res = client.get("/api/v1/districts/MH-04/positions", headers=headers)
    assert res.status_code == 403
    assert "RBAC Scope Violation" in res.json()["detail"]


def test_get_hoardings_statewide_and_district(client, admin_token):
    """Verify statewide and district hoardings."""
    headers = {"Authorization": f"Bearer {admin_token}"}
    res_all = client.get("/api/v1/hoardings", headers=headers)
    assert res_all.status_code == 200
    data_all = res_all.json()
    assert data_all["total_hoardings"] >= 108

    res_thane = client.get("/api/v1/districts/MH-04/hoardings", headers=headers)
    assert res_thane.status_code == 200
    data_thane = res_thane.json()
    assert data_thane["total_hoardings"] == 3
    h = data_thane["hoardings"][0]
    assert "scheme_name_en" in h
    assert "lat" in h
    assert "lon" in h


def test_get_district_media_monitoring(client, admin_token):
    """Verify clippings, social posts, and TV clips."""
    headers = {"Authorization": f"Bearer {admin_token}"}

    # Clippings
    res_clip = client.get("/api/v1/districts/MH-04/clippings", headers=headers)
    assert res_clip.status_code == 200
    data_clip = res_clip.json()
    assert data_clip["total_clippings"] == 4
    clip_id = data_clip["clippings"][0]["id"]

    # Social
    res_soc = client.get("/api/v1/districts/MH-04/social", headers=headers)
    assert res_soc.status_code == 200
    data_soc = res_soc.json()
    assert data_soc["total_social_posts"] == 4

    # TV
    res_tv = client.get("/api/v1/districts/MH-04/tv", headers=headers)
    assert res_tv.status_code == 200
    data_tv = res_tv.json()
    assert data_tv["total_tv_clips"] == 2

    # In-App Source Detail
    res_source = client.get(
        f"/api/v1/sources/clipping/{clip_id}",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert res_source.status_code == 200
    source_data = res_source.json()
    assert source_data["id"] == clip_id
    assert source_data["type"] == "clipping"
    assert "source_url" in source_data


def test_source_detail_requires_auth_and_district_scope(client, thane_collector_token, pune_collector_token):
    headers = {"Authorization": f"Bearer {thane_collector_token}"}
    clips = client.get("/api/v1/districts/MH-04/clippings", headers=headers).json()["clippings"]
    source_id = clips[0]["id"]

    assert client.get(f"/api/v1/sources/clipping/{source_id}").status_code in (401, 403)
    assert client.get(
        f"/api/v1/sources/clipping/{source_id}",
        headers={"Authorization": f"Bearer {thane_collector_token}"},
    ).status_code == 200
    assert client.get(
        f"/api/v1/sources/clipping/{source_id}",
        headers={"Authorization": f"Bearer {pune_collector_token}"},
    ).status_code == 404


def test_dio_without_district_claim_is_rejected(client):
    token = create_access_token(username="unscoped_dio", role=UserRole.DIO_DESK)
    response = client.get(
        "/api/v1/districts/MH-04/positions",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 403


def test_production_database_failure_does_not_open_demo_sqlite(monkeypatch):
    from fastapi import HTTPException
    from eureka.api.routers import foundation_router

    monkeypatch.setattr(foundation_router.settings, "ENVIRONMENT", "production")
    monkeypatch.setattr(foundation_router, "_target_engine", None)
    monkeypatch.setattr(foundation_router, "_SessionLocal", None)
    with patch("eureka.core.database.sync_engine.connect", side_effect=RuntimeError("database down")):
        with patch("eureka.api.routers.foundation_router.create_engine") as create_engine:
            with pytest.raises(HTTPException) as exc_info:
                foundation_router.get_engine()
            create_engine.assert_not_called()

    assert exc_info.value.status_code == 503
    assert foundation_router._target_engine is None
