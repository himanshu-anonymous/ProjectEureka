"""Level 1 tests for Unicode NFC normalization and CER/WER metric calculations."""

from __future__ import annotations

import pytest

from newspaper_ocr.evaluation.metrics import (
    COMPLETENESS_RUBRIC,
    READING_ORDER_RUBRIC,
    compute_cer,
    compute_wer,
)
from newspaper_ocr.evaluation.normalization import (
    NormalizationRuleSet,
    normalize_for_evaluation,
    normalize_nfc,
    tokenize_words,
)


def test_normalize_nfc_canonicalizes_decomposed_devanagari_sequences() -> None:
    # Unicode NFC canonicalizes both precomposed U+0958 ('क़') and NFD (U+0915 U+093C) identically
    # (U+0958 is in Unicode Composition Exclusions, so NFC form is U+0915 U+093C).
    decomposed = "\u0915\u093c\u0932\u092e"
    precomposed = "\u0958\u0932\u092e"
    assert decomposed != precomposed
    assert normalize_nfc(precomposed) == decomposed
    assert normalize_nfc(decomposed) == normalize_nfc(precomposed)


def test_normalize_nfc_rejects_non_string() -> None:
    with pytest.raises(TypeError):
        normalize_nfc(None)  # type: ignore[arg-type]


def test_normalize_for_evaluation_strips_zero_width_and_collapses_whitespace() -> None:
    raw = "  महाराष्ट्र\u200c\u200b   शासन \n\t २०२६  "
    assert normalize_for_evaluation(raw) == "महाराष्ट्र शासन २०२६"
    assert tokenize_words(raw) == ["महाराष्ट्र", "शासन", "२०२६"]

    keep_zw = NormalizationRuleSet(strip_zero_width=False)
    assert "\u200c" in normalize_for_evaluation(raw, rules=keep_zw)


def test_compute_cer_exact_and_edit_breakdown() -> None:
    exact = compute_cer("महाराष्ट्र\u0915\u093c", "महाराष्ट्र\u0958")
    assert exact.substitutions == 0
    assert exact.deletions == 0
    assert exact.insertions == 0
    assert exact.error_rate == 0.0

    # Ref="abcd" (4 chars), Hyp="axce" -> 2 substitutions ('b'->'x', 'd'->'e') => 0.5
    bd = compute_cer("abcd", "axce")
    assert bd.substitutions == 2
    assert bd.deletions == 0
    assert bd.insertions == 0
    assert bd.reference_length == 4
    assert bd.error_rate == pytest.approx(0.5)


def test_compute_wer_substitutions_deletions_insertions() -> None:
    ref = "मुंबई पुणे नागपूर नाशिक"
    hyp = "मुंबई सोलापूर नागपूर नाशिक छत्रपती"
    # 1 substitution (पुणे->सोलापूर), 1 insertion (छत्रपती) over 4 ref words => 2/4 = 0.5
    bd = compute_wer(ref, hyp)
    assert bd.substitutions == 1
    assert bd.deletions == 0
    assert bd.insertions == 1
    assert bd.reference_length == 4
    assert bd.hypothesis_length == 5
    assert bd.error_rate == pytest.approx(0.5)


def test_compute_cer_and_wer_reject_empty_reference() -> None:
    with pytest.raises(ValueError, match="Reference text cannot be empty"):
        compute_cer("   \u200b  ", "abc")
    with pytest.raises(ValueError, match="Reference text cannot be empty"):
        compute_wer("   ", "word")


def test_qualitative_rubrics_define_scales_1_to_5() -> None:
    assert set(READING_ORDER_RUBRIC.keys()) == {1, 2, 3, 4, 5}
    assert set(COMPLETENESS_RUBRIC.keys()) == {1, 2, 3, 4, 5}
