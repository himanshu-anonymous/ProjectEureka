"""Unit tests for Multilingual Indic Translation & Normalization Engine (Google AI Studio)."""

import json
from unittest.mock import MagicMock, patch

import httpx
import pytest

from eureka.llm.multilingual_translator import (
    translate_and_normalize_indic,
    translate_and_normalize_indic_async,
    _fallback_translation,
)


def test_translate_fallback_when_empty():
    res = translate_and_normalize_indic("")
    assert res["detected_language"] == "en"
    assert "english_translation" in res

    res_none = translate_and_normalize_indic(None)
    assert res_none["detected_language"] == "en"


def test_translate_fallback_indic_detection():
    sample = "बीड जिल्ह्यातील सर्व पीक विमा दावे रद्द"
    res = _fallback_translation(sample)
    assert res["detected_language"] == "mr"
    assert res["dialect_region"] == "Standard Marathi"
    assert res["extracted_district_code"] == "MH-20"
    assert res["marathi_translation"] == sample


def test_translate_mocked_gemini_success():
    mock_payload = {
        "detected_language": "mr",
        "dialect_region": "Marathwada",
        "marathi_translation": "बीड जिल्ह्यातील सर्व पीक विमा दावे रद्द",
        "english_translation": "All crop insurance claims in Beed district cancelled",
        "extracted_district_code": "MH-20",
        "extracted_department": "Agriculture Department",
    }

    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {
        "candidates": [{
            "content": {
                "parts": [{"text": json.dumps(mock_payload)}]
            }
        }]
    }

    with patch("eureka.llm.multilingual_translator.httpx.Client") as mock_client_cls:
        mock_client = MagicMock()
        mock_client.__enter__.return_value = mock_client
        mock_client.post.return_value = mock_resp
        mock_client_cls.return_value = mock_client

        with patch.dict("os.environ", {"GOOGLE_STUDIO_API_KEY": "test_key"}):
            res = translate_and_normalize_indic("बीड जिल्ह्यातील सर्व पीक विमा दावे रद्द")

            assert res["detected_language"] == "mr"
            assert res["extracted_district_code"] == "MH-20"
            assert "crop insurance" in res["english_translation"].lower()
            assert res["extracted_department"] == "Agriculture Department"


def test_translate_mocked_gemini_error_resilient_fallback():
    mock_resp = MagicMock()
    mock_resp.status_code = 503
    mock_resp.text = "Service Unavailable"

    with patch("eureka.llm.multilingual_translator.httpx.Client") as mock_client_cls:
        mock_client = MagicMock()
        mock_client.__enter__.return_value = mock_client
        mock_client.post.return_value = mock_resp
        mock_client_cls.return_value = mock_client

        with patch.dict("os.environ", {"GOOGLE_STUDIO_API_KEY": "test_key"}):
            res = translate_and_normalize_indic("Thane water supply disruption")
            # Should not raise exception, falls back safely
            assert res["detected_language"] == "en"
            assert res["extracted_district_code"] == "MH-04"
            assert "Thane" in res["english_translation"]


PUNE = "पुणे जिल्ह्यात मुसळधार पाऊस"


@pytest.fixture
def ask(monkeypatch):
    """Translate PUNE against scripted replies and return the result with the keys that were used."""
    monkeypatch.setenv("GOOGLE_STUDIO_API_KEY", "main")
    monkeypatch.setenv("GOOGLE_STUDIO_FALLBACK_API_KEYS", "second, third")

    def run(*replies):
        used, left = [], list(replies)

        def handler(request):
            used.append(request.headers["X-goog-api-key"])
            reply = left.pop(0)
            if isinstance(reply, Exception):
                raise reply
            answer = json.dumps({"english_text": "Heavy rain in Pune", "extracted_district_code": "MH-14"})
            return httpx.Response(reply, json={"candidates": [{"content": {"parts": [{"text": answer}]}}]})

        client = httpx.Client(transport=httpx.MockTransport(handler))
        monkeypatch.setattr("eureka.llm.multilingual_translator.httpx.Client", lambda **kwargs: client)
        return translate_and_normalize_indic(PUNE), used

    return run


def test_a_refused_key_hands_over_to_the_next_one(ask):
    result, used = ask(429, 403, 200)
    assert used == ["main", "second", "third"]
    assert result["english_translation"] == "Heavy rain in Pune"


def test_a_working_main_key_leaves_the_others_unused(ask):
    assert ask(200)[1] == ["main"]


def test_a_timeout_is_not_repeated_for_every_key(ask):
    result, used = ask(httpx.ReadTimeout("slow"))
    assert used == ["main"]
    assert result == _fallback_translation(PUNE)


def test_all_keys_refused_uses_the_fallback(ask):
    result, used = ask(429, 429, 429)
    assert len(used) == 3 and result == _fallback_translation(PUNE)


def test_the_district_comes_from_the_text_and_not_from_the_model(ask):
    assert ask(200)[0]["extracted_district_code"] == "MH-07"


@pytest.mark.asyncio
async def test_the_async_version_gives_the_same_answer(monkeypatch):
    monkeypatch.delenv("GOOGLE_STUDIO_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_STUDIO_FALLBACK_API_KEYS", raising=False)
    assert await translate_and_normalize_indic_async(PUNE) == _fallback_translation(PUNE)
