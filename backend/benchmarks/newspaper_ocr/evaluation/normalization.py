"""Explicit Unicode NFC normalization and evaluation tokenization helpers."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import List


@dataclass(frozen=True)
class NormalizationRuleSet:
    """Documents exact normalization rules applied during CER/WER scoring."""

    unicode_form: str = "NFC"
    collapse_whitespace: bool = True
    strip_zero_width: bool = True
    normalize_punctuation_spacing: bool = False


ZERO_WIDTH_RE = re.compile(r"[\u200B\u200C\u200D\uFEFF]")
WHITESPACE_RE = re.compile(r"\s+")


def normalize_nfc(text: str) -> str:
    """Apply canonical Unicode NFC normalization (consistent encoding, not OCR error correction)."""
    if not isinstance(text, str):
        raise TypeError(f"Expected str for NFC normalization, got {type(text).__name__}")
    return unicodedata.normalize("NFC", text)


def normalize_for_evaluation(
    text: str,
    rules: NormalizationRuleSet = NormalizationRuleSet(),
) -> str:
    """Normalize text deterministically for CER/WER comparison while preserving raw output separately."""
    out = unicodedata.normalize(rules.unicode_form, text)
    if rules.strip_zero_width:
        # Note: ZWNJ/ZWJ can exist inconsistently in OCR output vs keyboard references;
        # stripping them only in evaluation comparison is explicitly documented here.
        out = ZERO_WIDTH_RE.sub("", out)
    if rules.collapse_whitespace:
        out = WHITESPACE_RE.sub(" ", out).strip()
    return out


def tokenize_words(text: str, rules: NormalizationRuleSet = NormalizationRuleSet()) -> List[str]:
    """Tokenize normalized text on whitespace for deterministic WER calculation."""
    normalized = normalize_for_evaluation(text, rules=rules)
    if not normalized:
        return []
    return normalized.split(" ")
