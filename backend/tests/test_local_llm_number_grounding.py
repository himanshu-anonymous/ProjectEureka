"""Local LLM briefs may only state numbers found in the evidence they cite."""

import asyncio
import json

import httpx
import pytest

from eureka.copilot import local_llm_client as llc
from eureka.copilot.config import CopilotSettings
from eureka.copilot.evidence import EvidencePack
from eureka.copilot.verifier import ClaimVerifier


def _pack():
    pack = EvidencePack()
    pack.add_item(
        entity="Thane (MH-04)",
        metric="governance_score",
        value=88.4,
        raw_data={"unshown_total": 777},
    )
    pack.add_item(entity="Beed (MH-20)", metric="governance_score", value=61.0)
    pack.add_item(entity="Thane (MH-04)", metric="open_tickets", value=1234)
    pack.add_item(entity="Thane (MH-04)", metric="trend", value=-5)
    pack.add_item(entity="Thane (MH-04)", metric="risk", value=0.82)
    pack.add_item(
        entity="Water review (MH-04)",
        metric="text_snippet",
        value="Thane laid 5 km of pipe on 15 July 2026. Beed laid 12 km. पाच गावे जोडली.",
    )
    return pack


ALL_IDS = ["E1", "E2", "E3", "E4", "E5", "E6"]


@pytest.mark.parametrize(
    "answer",
    [
        "Thane (MH-04) scores 88.4 [E1].",
        "Thane scores about 88 [E1].",
        "ठाणे जिल्ह्याचा गुण ८८.४ आहे [E1].",
        "Thane has 1,234 open tickets [E3] and fell by 5 points [E4].",
        "Thane remains stable [E1].",
    ],
)
def test_supported_numbers_pass(answer):
    assert llc._ungrounded_numbers(answer, ["E1", "E3", "E4"], _pack()) == []


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        ("Thane scores 95.2 [E1].", [95.2]),
        ("ठाणे जिल्ह्याचा गुण ९५ आहे [E1].", [95.0]),
        ("Thane risk is 0.70 [E5].", [0.7]),
        ("Thane has 4 open tickets [E3].", [4.0]),
        ("Thane scores 61 [E1].", [61.0]),
    ],
    ids=["wrong", "wrong-devanagari", "near-risk", "district-code-digits", "uncited-item"],
)
def test_unsupported_numbers_are_reported(answer, expected):
    assert llc._ungrounded_numbers(answer, ["E1", "E3", "E5"], _pack()) == expected


@pytest.mark.parametrize(
    "answer",
    [
        "Thane scores 61 [E1][E2].",
        "Thane scores 61 [E1] and Beed scores 88.4 [E2].",
        "Thane is stable [E1]. It scores 61 [E2].",
        "Thane scores 88.4 [E2].",
        "Thane has 1 open ticket [E3][E5].",
        "Thane scores 88 [E1].",
        "Thane scores 88.0 [E1].",
        "Thane has 88.4 open tickets [E1][E3].",
        "Thane rose by 5 points [E4].",
        "Thane fell by 88.4 points [E1].",
        "Thane has 777 open tickets [E1].",
        "Thane laid 12 km of pipe [E6].",
        "Thane laid 7km of pipe [E6].",
        "Thane laid 3-5 km of pipe [E6].",
        "Thane laid seven km of pipe [E6].",
        "ठाण्यात सात गावे जोडली [E6].",
        "थाने (MH-04) में सात गांव जुड़े [E6].",
        "Thane has one open ticket [E3].",
        "Thane reported on 2026-07-16 [E6].",
        "Thane reported on 16/07/2026 [E6].",
        "Thane reported on 16 July 2026 [E6].",
        "ठाणे: १६ जुलै २०२६ [E6].",
        "Thane resolved ticket TKT-101 [E3].",
        "Thane (61) outperforms Beed (88.4) [E1][E2].",
        "Thane and Beed score 61 and 88.4 respectively [E1][E2].",
        "Thane, ahead of Beed at 88.4, has 61 [E1][E2].",
        "Thane leads Beed with 88.4 [E1][E2].",
        "Thane laid pipe for 5 days [E6].",
        "Thane laid 5 clinics [E6].",
        "Thane opened thirteen clinics [E6].",
        "Thane opened a dozen clinics [E6].",
        "ठाण्यात पंचवीस गावे जोडली [E6].",
        "Thane is stable [E2].",
        "Thane risk is 0.82% [E5].",
        "Thane risk is 28% [E5].",
    ],
)
def test_borrowed_or_invented_values_are_reported(answer):
    assert llc._ungrounded_numbers(answer, ALL_IDS, _pack())


@pytest.mark.parametrize(
    "answer",
    [
        "Thane scores 88.4 [E1] and Beed scores 61 [E2].",
        "Thane and Beed score 88.4 and 61 respectively [E1][E2].",
        "Thane scores 88.4. [E1] Beed scores 61. [E2]",
        "Thane is stable [E1]. It has 1,234 open tickets [E3].",
        "Thane has a risk of 0.8 [E5].",
        "Thane trend is -5 [E4].",
        "Thane laid 5km of pipe on 15/07/2026 [E6].",
        "Thane laid five km of pipe on July 15, 2026 [E6].",
        "ठाण्यात १५ जुलै २०२६ रोजी ५ किमी काम झाले [E6].",
        "Thane (88.4) outperforms Beed (61) [E1][E2].",
        "88.4 in Thane compares with 61 in Beed [E1][E2].",
        "Thane scores 88.4/100 [E1].",
        "Thane scores 88.4 out of 100.",
        "Thane risk is 82% [E5].",
        "ठाणे (MH-04) में कम से कम 1,234 शिकायतें [E3].",
        "Thane laid 5 kilometres of pipe [E6].",
        "Thane is one of the stable districts, and no one disputes this one [E1].",
    ],
)
def test_bound_values_pass(answer):
    assert llc._ungrounded_numbers(answer, ALL_IDS, _pack()) == []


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


@pytest.mark.parametrize(
    ("shown", "claimed", "supported"),
    [
        (500000, "5 lakh", True),
        (500000, "५ लाख", True),
        ("₹2.5 crore released", "2.5 crore", True),
        ("₹2.5 lakh released", "2.5 crore", False),
        (600000, "5 lakh", False),
    ],
)
def test_indian_scales_compare_by_value(shown, claimed, supported):
    pack = EvidencePack()
    pack.add_item(entity="Thane (MH-04)", metric="amount", value=shown)
    assert (llc._ungrounded_numbers(f"Thane received {claimed} [E1].", ["E1"], pack) == []) is supported


def _count_pack():
    pack = EvidencePack()
    pack.add_item(entity="Pune (MH-07)", metric="active_crisis_alerts", value=7)
    pack.add_item(entity="Pune (MH-07)", metric="open_rumor_tickets", value=3)
    pack.add_item(entity="Nagpur (MH-31)", metric="canonical_events_volume", value=120)
    return pack


@pytest.mark.parametrize(
    "answer",
    [
        "पुण्यात ७ लाखांहून अधिक सूचना आहेत [E1].",
        "Pune has 7k alerts [E1].",
        "Pune has 7 billion alerts [E1].",
        "Pune was calm for 7 weeks [E1].",
        "पुण्यात प्रमाण ७ टक्क्यांनी बदलले [E1].",
        "7 people died in Pune [E1].",
        "पुण्यात एकवीस सूचना आहेत [E1].",
        "Pune has twenty-seven alerts [E1].",
        "पुण्यात दोनशे सूचना आहेत [E1].",
        "Pune has no active alerts [E1].",
        "Pune received Rs 7 [E1].",
        "Pune alerts rose 7x [E1].",
        "Alerts in Pune doubled to 7 [E1].",
        "पुण्यात एकही सूचना नाही [E1].",
        "Pune has 7 open rumour tickets and 3 crisis alerts [E1][E2].",
        "पुण्यात ७ अफवा आणि ३ सूचना आहेत [E1][E2].",
    ],
)
def test_wrong_scale_unit_or_subject_is_reported(answer):
    assert llc._ungrounded_numbers(answer, ["E1", "E2"], _count_pack())


@pytest.mark.parametrize(
    "answer",
    [
        "नागपूरमध्ये १२० घटना नोंदल्या [E3].",
        "नागपुर में 120 घटनाएं दर्ज हुईं [E3].",
        "Pune has 7 alerts and 3 open rumour tickets [E1][E2].",
        "पुण्यात ७ सूचना आणि ३ अफवा आहेत [E1][E2].",
    ],
)
def test_correct_counts_are_accepted(answer):
    assert llc._ungrounded_numbers(answer, ["E1", "E2", "E3"], _count_pack()) == []


def test_model_claim_with_an_undeclared_number_is_dropped():
    claims = {
        "claims": [
            {"text": "Pune has 99.9 alerts.", "evidence": ["E1"], "numbers": []},
            {"text": "Pune has 7 alerts.", "evidence": ["E1"], "numbers": []},
        ]
    }
    result = asyncio.run(ClaimVerifier().verify_claims(claims, _count_pack(), max_failure_share=1.0))
    assert [claim.status for claim in result.claims if "99.9" in claim.text] != ["verified"]
    assert [claim.status for claim in result.claims if "7 alerts" in claim.text] == ["verified"]


def test_marathi_model_claim_about_an_uncited_district_is_dropped():
    claims = {"claims": [{"text": "नागपूरमध्ये ७ सूचना आहेत.", "evidence": ["E1"], "numbers": [{"value": 7, "evidence": "E1"}]}]}
    result = asyncio.run(ClaimVerifier().verify_claims(claims, _count_pack(), max_failure_share=1.0))
    assert not any(claim.status == "verified" for claim in result.claims)


@pytest.mark.parametrize(
    ("text", "numbers", "status"),
    [
        ("Pune has 999 alerts.", [{"value": "999 alerts", "evidence": "E1"}], "dropped"),
        ("Pune has 7 lakh alerts.", [], "dropped"),
        ("Pune has 99k alerts.", [], "dropped"),
        ("Pune has 7 alerts.", [7], "dropped"),
        ("Pune has 7 alerts within the 90-minute SLA.", [], "verified"),
        ("On 26 December 2026 Pune had 7 alerts.", [], "verified"),
        ("Pune is ranked 14 with 7 alerts [E1].", [], "verified"),
    ],
)
def test_claim_numbers_are_read_with_their_scale_and_context(text, numbers, status):
    pack = EvidencePack()
    pack.add_item(entity="Pune (MH-07)", metric="active_crisis_alerts", value=7, source_id="MH-07", raw_data={"rank": 14})
    claims = {"claims": [{"text": text, "evidence": ["E1"], "numbers": numbers}]}
    result = asyncio.run(ClaimVerifier().verify_claims(claims, pack, max_failure_share=1.0))
    assert result.claims[0].status == status
