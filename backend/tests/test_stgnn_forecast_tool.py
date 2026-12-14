from eureka.core.reference_data import DISTRICTS
from eureka.copilot import tools


def _forecast_fixture():
    return {
        "forecast_timestamp": "2026-01-02T00:00:00+00:00",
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
