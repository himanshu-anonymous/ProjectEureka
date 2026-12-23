import json
from datetime import datetime, timedelta, timezone

import pytest

from eureka.core.reference_data import DISTRICTS
from eureka.copilot import tools
from eureka.copilot.viewspec import ViewSpecBuilder


def _forecast_fixture():
    return {
        "forecast_timestamp": datetime.now(timezone.utc).isoformat(),
        "forecast_horizon_hours": 6,
        "provenance": "live_temporal_db",
        "district_risk_matrix": [
            {
                "district_code": code,
                "risk_score": 0.73 if code == "MH-04" else 0.2,
                "forecasted_volume_6h": 4.0,
                "forecasted_rumors_6h": 1.0,
            }
            for code, *_ in DISTRICTS
        ],
    }


def test_tool_forecast_uses_live_forecast_provenance(monkeypatch):
    monkeypatch.setattr(tools, "_validated_forecast_artifact", _forecast_fixture)
    monkeypatch.setattr(
        tools,
        "_run_live_forecast",
        lambda: (_ for _ in ()).throw(AssertionError("artifact should be used")),
    )
    principal = tools.CopilotPrincipal(username="state_admin", role="DG State Admin")

    response = tools.tool_forecast(principal, tools.ForecastArgs(district_code="MH-04"))

    assert response["data"]["provenance"] == "live_temporal_db"
    assert response["data"]["diffusion_risk_index"] == 0.73
    assert response["data"]["forecasted_volume_6h"] == 4.0
    assert response["source_status"] == "live"


def test_tool_forecast_preserves_district_rbac(monkeypatch):
    def should_not_be_called():
        raise AssertionError("forecast data must not be accessed for an unauthorized district")

    monkeypatch.setattr(tools, "_validated_forecast_artifact", should_not_be_called)
    monkeypatch.setattr(tools, "_run_live_forecast", should_not_be_called)
    principal = tools.CopilotPrincipal(
        username="thane_collector",
        role="District Collector",
        district_code="MH-04",
    )

    response = tools.tool_forecast(principal, tools.ForecastArgs(district_code="MH-03"))

    assert response["error"] == "PERMISSION_DENIED"


def test_tool_forecast_returns_unavailable_without_artifact_or_live_model(monkeypatch):
    monkeypatch.setattr(tools, "_validated_forecast_artifact", lambda: None)
    monkeypatch.setattr(
        tools,
        "_run_live_forecast",
        lambda: (_ for _ in ()).throw(FileNotFoundError("missing checkpoint")),
    )
    principal = tools.CopilotPrincipal(username="state_admin", role="DG State Admin")

    response = tools.tool_forecast(principal, tools.ForecastArgs(district_code="MH-04"))

    assert response["error"] == "FORECAST_UNAVAILABLE"
    assert response["source_status"] == "unavailable"


@pytest.mark.parametrize("age_hours", [5, 6, 7])
def test_tool_forecast_validates_real_artifact_timestamp(monkeypatch, tmp_path, age_hours):
    artifact = _forecast_fixture()
    artifact["forecast_timestamp"] = (
        datetime.now(timezone.utc) - timedelta(hours=age_hours)
    ).isoformat()
    path = tmp_path / "stgnn_forecast.json"
    path.write_text(json.dumps(artifact), encoding="utf-8")
    monkeypatch.setenv("STGNN_FORECAST_ARTIFACT", str(path))

    def _no_live_model():
        if age_hours < 6:
            pytest.fail("Fresh artifact must avoid live inference")
        raise FileNotFoundError("missing checkpoint")

    monkeypatch.setattr(tools, "_run_live_forecast", _no_live_model)
    principal = tools.CopilotPrincipal(username="state_admin", role="DG State Admin")
    response = tools.tool_forecast(principal, tools.ForecastArgs(district_code="MH-04"))

    if age_hours < 6:
        assert response["source_status"] == "live"
        assert response["data"]["as_of"] == artifact["forecast_timestamp"]
        assert response["data"]["diffusion_risk_index"] == 0.73
    else:
        assert response["source_status"] == "unavailable"
        assert response["error"] == "FORECAST_UNAVAILABLE"
        assert response["reason"] == "stale_artifact"
        assert response["max_age_seconds"] == 21600
        assert age_hours * 3600 <= response["artifact_age_seconds"] < age_hours * 3600 + 30
        assert "data" not in response


def test_tool_forecast_stale_artifact_uses_fresh_live_model(monkeypatch, tmp_path):
    artifact = _forecast_fixture()
    artifact["forecast_timestamp"] = (
        datetime.now(timezone.utc) - timedelta(hours=7)
    ).isoformat()
    path = tmp_path / "stgnn_forecast.json"
    path.write_text(json.dumps(artifact), encoding="utf-8")
    monkeypatch.setenv("STGNN_FORECAST_ARTIFACT", str(path))
    fresh = _forecast_fixture()
    monkeypatch.setattr(tools, "_run_live_forecast", lambda: fresh)

    principal = tools.CopilotPrincipal(username="state_admin", role="DG State Admin")
    response = tools.tool_forecast(principal, tools.ForecastArgs(district_code="MH-04"))

    assert response["source_status"] == "live"
    assert response["data"]["as_of"] == fresh["forecast_timestamp"]
    assert response["data"]["source_table"] == "live_temporal_db"


@pytest.mark.parametrize("error_code", ["NOT_FOUND", "PERMISSION_DENIED"])
def test_viewspec_distinguishes_nested_tool_errors_from_rbac(error_code):
    view = ViewSpecBuilder.build_from_tool_result(
        "forecast",
        {"data": {"error": error_code}, "source_status": "unavailable"},
    )

    if error_code == "PERMISSION_DENIED":
        assert view.title == "Access Restricted"
        assert "authorization" in view.to_openui_lang()
    else:
        assert view.title == "Data Unavailable"
        assert view.source_status == "unavailable"
        assert "authorization" not in view.to_openui_lang()
        assert view.fallback is True
