"""Local LLM briefs may only state numbers found in the evidence they cite."""

import json

import httpx
import pytest

from eureka.copilot import local_llm_client as llc
from eureka.copilot.config import CopilotSettings
from eureka.copilot.evidence import EvidencePack


def _pack():
    pack = EvidencePack()
    pack.add_item(
        entity="Thane (MH-04)",
        metric="governance_score",
        value=88.4,
        raw_data={"open_tickets": 1234, "trend": -5, "risk": 0.82},
    )
    pack.add_item(entity="Beed (MH-20)", metric="governance_score", value=61.0)
    return pack


@pytest.mark.parametrize(
    "answer",
    [
        "Thane (MH-04) scores 88.4 [E1].",
        "Thane scores about 88 [E1].",
        "ठाणे जिल्ह्याचा गुण ८८.४ आहे [E1].",
        "Thane has 1,234 open tickets and fell by 5 points [E1].",
        "Thane remains stable [E1].",
    ],
)
def test_supported_numbers_pass(answer):
    assert llc._ungrounded_numbers(answer, ["E1"], _pack()) == []


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        ("Thane scores 95.2 [E1].", [95.2]),
        ("ठाणे जिल्ह्याचा गुण ९५ आहे [E1].", [95.0]),
        ("Thane risk is 0.70 [E1].", [0.7]),
        ("Thane has 4 open tickets [E1].", [4.0]),
        ("Thane scores 61 [E1].", [61.0]),
    ],
    ids=["wrong", "wrong-devanagari", "near-risk", "district-code-digits", "uncited-item"],
)
def test_unsupported_numbers_are_reported(answer, expected):
    assert llc._ungrounded_numbers(answer, ["E1"], _pack()) == expected


@pytest.mark.asyncio
@pytest.mark.parametrize(("score", "accepted"), [("88.4", True), ("95.2", False)])
async def test_synthesize_brief_rejects_ungrounded_numbers(monkeypatch, score, accepted):
    monkeypatch.setattr(
        llc,
        "get_copilot_settings",
        lambda: CopilotSettings(COPILOT_ENABLED=True, COPILOT_LOCAL_LLM_URL="http://llm/v1"),
    )
    content = json.dumps({"answer": f"Thane scores {score} [E1].", "cited_ids": ["E1"], "abstained": False})
    transport = httpx.MockTransport(
        lambda _request: httpx.Response(200, json={"choices": [{"message": {"content": content}}]})
    )
    real_client = httpx.AsyncClient
    monkeypatch.setattr(llc.httpx, "AsyncClient", lambda **_kwargs: real_client(transport=transport))

    brief = await llc.LocalLLMClient().synthesize_brief(query="Thane score", evidence_pack=_pack())
    assert (brief is not None) is accepted
