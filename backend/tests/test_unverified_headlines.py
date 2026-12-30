"""District officers get counts from unverified news, never its headlines."""

import pytest

from eureka.copilot import analytical_tools
from eureka.copilot.tools import CopilotPrincipal
from eureka.models.orm import FactCheckTicket
from pipeline_db import PipelineDb, canonical_event

ADMIN = CopilotPrincipal(username="dg", role="DG State Admin")
COLLECTOR = CopilotPrincipal(username="collector.beed", role="District Collector", district_code="MH-20")
HIDDEN = "Crop insurance scandal nobody has verified"
SHOWN = "Crop insurance delay confirmed"


@pytest.fixture(autouse=True)
def stories(monkeypatch):
    db = PipelineDb()
    monkeypatch.setattr(analytical_tools, "sync_db_context", db.context)
    monkeypatch.setattr(analytical_tools, "_db_available_fast", lambda: True)
    monkeypatch.setattr("eureka.copilot.hybrid_retriever.hybrid_retrieve", lambda *a, **k: {"hits": []})
    beed = {"district_code": "MH-20", "district_name": "Beed", "sentiment_label": "negative"}
    hidden = canonical_event(title=HIDDEN, sentiment_score=-0.9, **beed)
    db.add(
        hidden, canonical_event(title=SHOWN, sentiment_score=-0.6, status="approved", verification_status="VERIFIED", **beed),
        FactCheckTicket(
            canonical_event_id=hidden.id, claim_text="crop insurance", event_timestamp=hidden.first_detected_at,
            is_rumor=True, status="OPEN", origin="demo",
        ),
    )


@pytest.mark.parametrize("tool", [
    lambda user: analytical_tools.temporal_anomaly_drilldown("MH-20", user_claims=user),
    lambda user: analytical_tools.scheme_grievance_matrix("crop insurance", district_codes=["MH-20"], user_claims=user),
])
def test_only_a_state_admin_reads_an_unverified_headline(tool):
    for_collector = str(tool(COLLECTOR))
    assert HIDDEN not in for_collector and SHOWN in for_collector
    assert HIDDEN in str(tool(ADMIN))


def test_sample_rumours_are_not_counted():
    row, = analytical_tools.scheme_grievance_matrix("crop insurance", district_codes=["MH-20"], user_claims=ADMIN)["data"]["matrix"]
    assert (row["matching_events"], row["open_rumor_tickets"]) == (2, 0)
