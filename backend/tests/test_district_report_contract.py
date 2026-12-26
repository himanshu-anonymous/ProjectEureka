"""The district feeds in MCC need a successful empty leaderboard for an empty scope."""

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from eureka.api import reports_router
from eureka.api.auth import TokenData
from eureka.db.models import MediaEvent
from eureka.models.enums import UserRole


@pytest.mark.parametrize("role", [UserRole.DG_STATE_ADMIN, UserRole.DISTRICT_COLLECTOR])
def test_empty_district_report_is_a_success(monkeypatch, role):
    engine = create_engine("sqlite://")
    MediaEvent.__table__.create(engine)
    monkeypatch.setattr(reports_router, "sync_db_context", lambda: Session(engine))
    officer = TokenData(username="test", role=role, district_code="MH-03")

    report = reports_router.get_district_performance_report(officer)

    assert report["status"] == "success"
    assert report["evaluated_rows"] == 0
    assert report["leaderboard"] == []
