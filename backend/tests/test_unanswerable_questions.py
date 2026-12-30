"""Questions about subjects the platform does not record."""

import json
import re
import uuid

import pytest
from fastapi import HTTPException

from eureka.api.auth import TokenData
from eureka.copilot import router
from eureka.copilot.config import CopilotSettings
from eureka.copilot.evidence import build_evidence_pack_from_tool_data
from eureka.copilot.intent_gate import classify_nirdeshak_intent
from eureka.copilot.viewspec import ViewSpecBuilder
from eureka.models.enums import UserRole


@pytest.mark.parametrize("query", [
    "Who won last night's cricket match in Nagpur?",
    "Give me the home phone number of the tehsildar in Jalna.",
    "What will onions sell for at the Lasalgaon market next Friday?",
    "1994 में धुले में कितने लोगों को पोलियो का टीका लगा था?",
    "जालना के तहसीलदार का घर का फ़ोन नंबर दीजिए।",
    "काल रात्री नागपूरचा क्रिकेट सामना कोणी जिंकला?",
])
def test_unrecorded_subjects_are_refused_even_with_a_district(query):
    assert classify_nirdeshak_intent(query).intent_type == "out_of_scope_blocked"


@pytest.mark.parametrize("query", [
    "Are there open rumours about the cricket stadium in Nagpur?",
    "Summarise complaints about onion market prices in Nashik.",
    "लातूरमध्ये जनभावनेचा काय प्रभाव आहे?",
    "फ़ोन पर बताने के लिए जलगांव का सार दो पंक्तियों में दीजिए।",
    "How did Pune perform in 2025?",
    "Farmers protest over onion market price in Nashik",
    "Security alerts for the cricket match in Nagpur",
    "Is there anger about petrol prices in Pune?",
    "Sentiment around the Marathi film controversy in Kolhapur",
    "Are film shootings causing traffic problems in Mumbai?",
    "Do this week's scores match last week's result?",
    "नाशिकमध्ये कांदा बाजारभाव आंदोलन स्थिती",
    "जनता का भाव क्या है पुणे में",
    "पेट्रोल के दाम पर नागपुर में विरोध",
    "चित्रपट वादावरून कोल्हापुरात तणाव",
])
def test_recorded_subjects_still_go_to_retrieval(query):
    assert classify_nirdeshak_intent(query).intent_type != "out_of_scope_blocked"


@pytest.mark.asyncio
async def test_a_failed_turn_with_no_matching_tool_abstains(monkeypatch):
    async def fail(*_args, **_kwargs):
        raise RuntimeError("model unavailable")

    async def no_audit(**_kwargs):
        return uuid.uuid4()

    settings = CopilotSettings(COPILOT_ENABLED=True, COPILOT_MEMORY_ENABLED=False)
    monkeypatch.setattr(router, "get_copilot_settings", lambda: settings)
    monkeypatch.setattr(router, "record_agent_run", no_audit)
    monkeypatch.setattr(router, "hybrid_retrieve", lambda *_a, **_k: {"hits": []})
    monkeypatch.setattr(router._gemma_client, "generate", fail)
    request = router.CopilotQueryRequest(query="Please tell me something useful", language="en")
    user = TokenData(username="dg_admin", role=UserRole.DG_STATE_ADMIN)
    response = await router.copilot_query(request, current_user=user)
    stream = "".join([event async for event in response.body_iterator])
    done = json.loads(re.findall(r"event: done\ndata: (\{.*\})", stream)[-1])
    assert done["abstained"] is True
    assert "Leaderboard" not in stream


def test_every_matrix_row_has_evidence_and_missing_sentiment_is_not_zero():
    row = {"matching_events": 0, "negative_events": 0, "negative_ratio": None, "mean_sentiment": None}
    matrix = [{**row, "district_code": f"MH-{code:02d}", "district_name": f"District {code}"} for code in range(1, 37)]
    result = {"data": {"topic": "water", "matrix": matrix}}
    pack = build_evidence_pack_from_tool_data("scheme_grievance_matrix", result, scope="state")
    assert len(pack.items) == 36
    view = ViewSpecBuilder.build_from_tool_result("scheme_grievance_matrix", result).to_openui_lang()
    assert "No data" in view


@pytest.mark.asyncio
async def test_a_failed_purge_is_not_reported_as_done(monkeypatch):
    class Broken:
        async def delete_all_user_memories(self, *_args, **_kwargs):
            return False

    monkeypatch.setattr(router, "get_memory_manager", Broken)
    with pytest.raises(HTTPException) as error:
        await router.purge_all_my_memories(TokenData(username="dg_admin", role=UserRole.DG_STATE_ADMIN))
    assert error.value.status_code == 503


@pytest.mark.parametrize("query", [
    "मेरे जिले की स्थिति बताओ", "जनभावना कशी आहे", "sentiment kasa aahe", "Show pillar breakdown",
    "Any problems this week?", "Where is response slow?", "latest updates", "आजची परिस्थिती",
])
def test_everyday_status_questions_are_answered(query):
    assert router._SCORE_QUERY_RE.search(query)


@pytest.mark.parametrize("query", ["tender bid status", "problems with my password", "response from the vendor"])
def test_unrelated_questions_do_not_get_the_score_table(query):
    assert not router._SCORE_QUERY_RE.search(query)
