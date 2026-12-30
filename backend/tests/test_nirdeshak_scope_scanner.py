"""The scope scanner must see inflected, escaped and structured mentions, but not ordinary words."""

import json

import pytest

from eureka.copilot.evidence import EvidencePack
from eureka.copilot.policy_guardrail import NirdeshakPolicyGuardrail, _extract_district_mentions
from eureka.copilot.intent_router import detect_analytical_plan, match_fast_path
from eureka.copilot.tools import CopilotPrincipal, extract_districts_from_query
from eureka.copilot.verifier import ClaimVerifier, VerificationResult, VerifiedClaim

COLLECTOR = CopilotPrincipal(username="collector", role="District Collector", district_code="MH-03")

INFLECTED = {
    "MH-01": "मुंबई शहरातही मुंबई शहराच्या",
    "MH-02": "मुंबई उपनगरातही मुंबई उपनगराच्या",
    "MH-03": "पालघरातही पालघरच्या",
    "MH-04": "ठाण्यातही ठाण्याच्या",
    "MH-05": "रायगडातही रायगडच्या",
    "MH-06": "रत्नागिरीतही रत्नागिरीच्या",
    "MH-07": "पुण्यातही पुण्याच्या",
    "MH-08": "साताऱ्यातही साताऱ्याच्या",
    "MH-09": "सोलापुरातही सोलापूरच्या",
    "MH-10": "कोल्हापुरातही कोल्हापूरच्या",
    "MH-11": "सांगलीतही सांगलीच्या",
    "MH-12": "सिंधुदुर्गातही सिंधुदुर्गच्या",
    "MH-13": "लातुरातही लातूरच्या",
    "MH-14": "धाराशिवातही धाराशिवच्या",
    "MH-15": "नांदेडातही नांदेडच्या",
    "MH-16": "हिंगोलीतही हिंगोलीच्या",
    "MH-17": "छत्रपती संभाजीनगरातही छत्रपती संभाजीनगरच्या",
    "MH-18": "जालन्यातही जालन्याच्या",
    "MH-19": "परभणीतही परभणीच्या",
    "MH-20": "बीडमध्येही बीडच्या",
    "MH-21": "नाशकातही नाशिकच्या",
    "MH-22": "जळगावातही जळगावच्या",
    "MH-23": "धुळ्यातही धुळ्याच्या",
    "MH-24": "नंदुरबारातही नंदुरबारच्या",
    "MH-25": "अहिल्यानगरातही अहिल्यानगरच्या",
    "MH-26": "अमरावतीतही अमरावतीच्या",
    "MH-27": "बुलढाण्यातही बुलढाण्याच्या",
    "MH-28": "वाशिमातही वाशिमच्या",
    "MH-29": "यवतमाळातही यवतमाळच्या",
    "MH-30": "अकोल्यातही अकोल्याच्या",
    "MH-31": "नागपुरातही नागपूरच्या",
    "MH-32": "वर्ध्यातही वर्ध्याच्या",
    "MH-33": "भंडाऱ्यातही भंडाऱ्याच्या",
    "MH-34": "गोंदियातही गोंदियाच्या",
    "MH-35": "गडचिरोलीतही गडचिरोलीच्या",
    "MH-36": "चंद्रपुरातही चंद्रपूरच्या",
}
# Each entry holds the locative and the genitive, split in half by word count.
CASES = [
    (code, " ".join(words))
    for code, text in INFLECTED.items()
    for half in [len(text.split()) // 2]
    for words in (text.split()[:half], text.split()[half:])
]


def test_every_district_is_covered():
    assert len(INFLECTED) == 36


@pytest.mark.parametrize(("code", "name"), CASES)
def test_inflected_names_resolve_to_their_district(code, name):
    assert _extract_district_mentions(f"{name} हीच परिस्थिती आहे.") == {code}


@pytest.mark.parametrize(
    ("code", "text"),
    [
        ("MH-01", "मुंबईतील पाणीपुरवठा"),
        ("MH-01", "मुंबईतही पाऊस"),
        ("MH-04", "नवी मुंबईतही पाऊस"),
        ("MH-14", "उस्मानाबादच्या शेतकऱ्यांना"),
        ("MH-14", "उस्मानाबादेतही पाऊस"),
        ("MH-17", "औरंगाबादमधील रस्ते"),
        ("MH-17", "संभाजीनगरातही पाऊस"),
        ("MH-25", "अहमदनगरातही पाऊस"),
        ("MH-08", "सतारा जिले में बारिश"),
        ("MH-35", "गढ़चिरौली में बारिश"),
        ("MH-08", "सातार्‍यातही पाऊस"),
        ("MH-04", "थाने जिले में बारिश"),
        ("MH-04", "ठाणे पोलीस ठाण्यात तक्रार"),
        ("MH-15", "नान्देड में बारिश"),
        ("MH-36", "चन्द्रपुर में बारिश"),
        ("MH-05", "Flooding was reported in Pen taluka."),
        ("MH-05", "Flooding was reported in Pen."),
        ("MH-05", "Pen saw protests."),
        ("MH-20", "Bid saw flooding."),
        ("MH-20", "Relief reached Bid district."),
    ],
)
def test_former_names_and_spelling_variants(code, text):
    assert _extract_district_mentions(text) == {code}


def test_hindi_thane_beside_another_district_is_a_place():
    assert _extract_district_mentions("थाने और पालघर में बारिश") == {"MH-03", "MH-04"}
    assert _extract_district_mentions("पालघर, थाने में बारिश") == {"MH-03", "MH-04"}
    assert _extract_district_mentions("पालघर में अस्पताल और थाने बने") == {"MH-03"}


@pytest.mark.parametrize(
    "text",
    [
        "पोलीस ठाण्यात तक्रार नोंदवली.",
        "पोलिस ठाणे येथे बैठक झाली.",
        "पुलिस थाने में शिकायत दर्ज हुई।",
        "थाने में शिकायत दर्ज हुई।",
        "शाळेचा वर्धापन दिन साजरा झाला.",
        "महात्मा फुले पुण्यतिथी कार्यक्रम.",
        "बीडी कामगारांची नोंदणी सुरू आहे.",
        "The lowest bid was accepted for the road tender.",
        "Officers signed with a pen.",
        "शेतकऱ्यांना मदत मिळाली.",
        "नाशकारक किडीचा प्रादुर्भाव.",
    ],
)
def test_ordinary_sentences_name_no_district(text):
    assert _extract_district_mentions(text) == set()


def _enforce(text="", **verification):
    pack = EvidencePack()
    pack.add_item(entity="Palghar (MH-03)", metric="score", value=70)
    result = VerificationResult(**verification)
    return NirdeshakPolicyGuardrail().evaluate_and_enforce(
        response_text=text, principal=COLLECTOR, evidence_pack=pack, verification_result=result
    )


@pytest.mark.parametrize("escaped", [True, False])
@pytest.mark.parametrize("brief", ["ठाणे जिल्ह्यात हीच परिस्थिती आहे [E1]", "ठाण्यातही हीच परिस्थिती आहे [E1]"])
def test_marathi_leak_is_blocked_whatever_the_encoding(brief, escaped):
    res = _enforce(f"<Callout message={json.dumps(brief, ensure_ascii=escaped)} />")
    assert res.leaked_districts == ["MH-04"]


@pytest.mark.parametrize("field", ["gaps", "follow_ups", "suggested_questions", "what_was_found", "what_is_missing"])
def test_structured_text_is_scanned(field):
    assert _enforce("Palghar is stable [E1].", **{field: ["Thane is worse"]}).leaked_districts == ["MH-04"]


def test_claim_text_is_scanned():
    claims = [VerifiedClaim(text="Thane is worse", evidence=["E1"])]
    assert _enforce("Palghar is stable [E1].", claims=claims).leaked_districts == ["MH-04"]


@pytest.mark.parametrize("language", ["en", "hi", "mr"])
def test_default_abstentions_stay_in_scope(language):
    verifier, pack = ClaimVerifier(), EvidencePack()
    for result in (
        VerificationResult(abstained=True),
        verifier._build_empty_pack_abstention(language, "status"),
        verifier._build_no_claims_abstention(language, "status", [], pack),
        verifier._build_high_failure_abstention(language, "status", 1, 1, pack, []),
    ):
        res = NirdeshakPolicyGuardrail().evaluate_and_enforce(
            response_text=result.render_output_text(language),
            principal=COLLECTOR,
            evidence_pack=pack,
            verification_result=result,
        )
        assert "rbac_scope_leak_blocked" not in res.guardrail_interventions


def test_claim_that_lost_its_evidence_is_flagged():
    kept, lost = VerifiedClaim(text="Stable", evidence=["E1"]), VerifiedClaim(text="Worse", evidence=["E7"])
    _enforce("Palghar is stable [E1].", claims=[kept, lost])
    assert kept.status == "verified"
    assert lost.status == "flagged" and lost.evidence == []


@pytest.mark.parametrize(
    "text, code",
    [
        ("Nashikmadhe purat 45 jananche mrutyu", "MH-21"),
        ("Punyat pani tanchai", "MH-07"),
        ("Punyatil rugnalay", "MH-07"),
        ("Nagpurat paus", "MH-31"),
        ("Sataryatil shala", "MH-08"),
        ("Amaravati market", "MH-26"),
        ("Raigarh fort road", "MH-05"),
        ("Sholapur textile", "MH-09"),
        ("शोलापुर जिले का स्कोर", "MH-09"),
        ("नगर जिल्ह्यात पाऊस", "MH-25"),
        ("NashikRains trending", "MH-21"),
        ("Na**shik** floods", "MH-21"),
        ("Na\u200bshik floods", "MH-21"),
        ("Na\u200dshik floods", "MH-21"),
        ("score of MH\u201321", "MH-21"),
        ("MH-21 FY 2026: 412 open grievances", "MH-21"),
        ("MH-21 GR 4120 issued", "MH-21"),
        ("Naashik score", "MH-21"),
        ("N\u0101shik score", "MH-21"),
        ("nashik_score", "MH-21"),
        ("Sambhaji Nagar score", "MH-17"),
        ("MH/21 score", "MH-21"),
        ("एमएच-२१ स्कोअर", "MH-21"),
        ("शोलापूर जिल्हा कामगिरी", "MH-09"),
        ("अकोल्यात स्कोअर किती", "MH-30"),
        ("Punyat score kiti", "MH-07"),
    ],
)
def test_other_ways_of_writing_a_district_are_seen(text, code):
    assert _extract_district_mentions(text) == {code}
    assert extract_districts_from_query(text) == [code]


@pytest.mark.parametrize(
    "text",
    [
        "Bombay High Court order",
        "मुंबई उच्च न्यायालयाचा आदेश",
        "Pen drive seized",
        "What is the bid price for road tender",
        "Report sent to the Mantralaya",
        "शहर नगर विकास आराखडा",
        "Punya tithi",
    ],
)
def test_phrases_that_name_no_district_are_ignored(text):
    assert _extract_district_mentions(text) == set()
    assert extract_districts_from_query(text) == []


@pytest.mark.parametrize("query", ["Show sentiment anomaly", "Border spillover risk", "sentiment trend line chart"])
def test_no_district_is_assumed_for_a_statewide_officer(query):
    admin = CopilotPrincipal(username="admin", role="DG State Admin")
    assert "MH-04" not in str(detect_analytical_plan(query, admin))
    match = match_fast_path(query, admin)
    assert match is None or "MH-04" not in str(match[1])


def test_cities_of_other_states_are_not_used_to_tag_news():
    from eureka.ingestion.district_tagger import extract_district_codes_from_text

    assert extract_district_codes_from_text("Amaravati and Raigarh projects approved") == []
