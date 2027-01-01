"""CER, WER, reading-order, and completeness evaluation metrics."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Sequence, TypeVar

from .normalization import NormalizationRuleSet, normalize_for_evaluation, tokenize_words

T = TypeVar("T")


@dataclass(frozen=True)
class EditDistanceBreakdown:
    """Detailed Levenshtein edit breakdown (Substitutions, Deletions, Insertions)."""

    substitutions: int
    deletions: int
    insertions: int
    reference_length: int
    hypothesis_length: int
    error_rate: float


@dataclass(frozen=True)
class PageAccuracyMetrics:
    """Combined CER, WER, and qualitative rubric record for one evaluated page."""

    cer: EditDistanceBreakdown
    wer: EditDistanceBreakdown
    normalization_rules: NormalizationRuleSet
    reading_order_score: int | None = None      # 1..5 rubric when manually scored
    reading_order_notes: str = ""
    completeness_score: int | None = None       # 1..5 rubric when manually scored
    completeness_notes: str = ""


def _levenshtein_edits(ref: Sequence[T], hyp: Sequence[T]) -> tuple[int, int, int]:
    """Compute minimum (substitutions, deletions, insertions) from ref -> hyp via DP."""
    n = len(ref)
    m = len(hyp)

    # dp[i][j] = (total_cost, S, D, I)
    prev_cost = list(range(m + 1))
    prev_s = [0] * (m + 1)
    prev_d = [0] * (m + 1)
    prev_i = list(range(m + 1))

    for i in range(1, n + 1):
        curr_cost = [i] + [0] * m
        curr_s = [0] * (m + 1)
        curr_d = [i] + [0] * m
        curr_i = [0] * (m + 1)

        r_tok = ref[i - 1]
        for j in range(1, m + 1):
            h_tok = hyp[j - 1]
            sub_cost = 0 if r_tok == h_tok else 1

            c_sub = prev_cost[j - 1] + sub_cost
            c_del = prev_cost[j] + 1
            c_ins = curr_cost[j - 1] + 1

            if c_sub <= c_del and c_sub <= c_ins:
                curr_cost[j] = c_sub
                curr_s[j] = prev_s[j - 1] + sub_cost
                curr_d[j] = prev_d[j - 1]
                curr_i[j] = prev_i[j - 1]
            elif c_del <= c_ins:
                curr_cost[j] = c_del
                curr_s[j] = prev_s[j]
                curr_d[j] = prev_d[j] + 1
                curr_i[j] = prev_i[j]
            else:
                curr_cost[j] = c_ins
                curr_s[j] = curr_s[j - 1]
                curr_d[j] = curr_d[j - 1]
                curr_i[j] = curr_i[j - 1] + 1

        prev_cost, prev_s, prev_d, prev_i = curr_cost, curr_s, curr_d, curr_i

    return prev_s[m], prev_d[m], prev_i[m]


def compute_cer(
    reference: str,
    hypothesis: str,
    rules: NormalizationRuleSet = NormalizationRuleSet(),
) -> EditDistanceBreakdown:
    """Calculate Character Error Rate: (S + D + I) / len(ref_chars)."""
    ref_norm = normalize_for_evaluation(reference, rules=rules)
    hyp_norm = normalize_for_evaluation(hypothesis, rules=rules)

    ref_chars = list(ref_norm)
    hyp_chars = list(hyp_norm)
    if not ref_chars:
        raise ValueError("Reference text cannot be empty when computing CER.")

    subs, dels, ins = _levenshtein_edits(ref_chars, hyp_chars)
    rate = (subs + dels + ins) / len(ref_chars)
    return EditDistanceBreakdown(
        substitutions=subs,
        deletions=dels,
        insertions=ins,
        reference_length=len(ref_chars),
        hypothesis_length=len(hyp_chars),
        error_rate=rate,
    )


def compute_wer(
    reference: str,
    hypothesis: str,
    rules: NormalizationRuleSet = NormalizationRuleSet(),
) -> EditDistanceBreakdown:
    """Calculate Word Error Rate: (S + D + I) / len(ref_words)."""
    ref_words = tokenize_words(reference, rules=rules)
    hyp_words = tokenize_words(hypothesis, rules=rules)
    if not ref_words:
        raise ValueError("Reference text cannot be empty when computing WER.")

    subs, dels, ins = _levenshtein_edits(ref_words, hyp_words)
    rate = (subs + dels + ins) / len(ref_words)
    return EditDistanceBreakdown(
        substitutions=subs,
        deletions=dels,
        insertions=ins,
        reference_length=len(ref_words),
        hypothesis_length=len(hyp_words),
        error_rate=rate,
    )


READING_ORDER_RUBRIC: Dict[int, str] = {
    5: "Sequential multi-column reading order preserved; headlines precede corresponding body text.",
    4: "Mostly sequential; minor sidebar/caption displacement without breaking main story flow.",
    3: "Noticeable column interleaving across 2+ columns, though paragraphs remain readable.",
    2: "Severe cross-column horizontal line merging across broadsheet columns.",
    1: "Unreadable or scrambled token sequence.",
}

COMPLETENESS_RUBRIC: Dict[int, str] = {
    5: "All visible headlines, body paragraphs, captions, and datelines captured (>=98% regions).",
    4: "Main articles complete; minor loss of small captions, footers, or low-contrast ad copy.",
    3: "One or more secondary boxes, captions, or column tails missing.",
    2: "Substantial body paragraphs or whole columns missing.",
    1: "Most page content missing or blank output.",
}
