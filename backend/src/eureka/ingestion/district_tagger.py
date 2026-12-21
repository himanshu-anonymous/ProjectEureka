"""Shared 36-district entity tagging helpers for multi-channel ingestion."""

import re
from typing import List, Optional

from eureka.copilot.entity_linking import link_entities
from eureka.core.exceptions import DataValidationError
from eureka.core.reference_data import validate_district_code

_DISTRICT_CODE_RE = re.compile(r"\bMH[-_\s]?([0-3]?\d)\b", re.IGNORECASE)


def extract_district_codes_from_text(
    text: str,
    *,
    fallback_code: Optional[str] = None,
) -> List[str]:
    """Extract canonical MH-01..MH-36 district codes from multilingual text.

    Reuses the Nirdeshak multilingual entity-linking catalog (Marathi, Hindi,
    English, and former district names) alongside explicit MH-XX mentions.
    """
    codes: List[str] = []
    seen = set()

    if text:
        candidates = []
        norm_text = text.lower()

        for match in _DISTRICT_CODE_RE.finditer(text):
            try:
                canonical = validate_district_code(f"MH-{int(match.group(1)):02d}")
            except DataValidationError:
                continue
            candidates.append((1.1, match.start(), -len(match.group(0)), canonical))

        for linked in link_entities(text):
            if linked.category != "district":
                continue
            try:
                canonical = validate_district_code(linked.canonical_id)
            except DataValidationError:
                continue
            pos = norm_text.find(linked.matched_term.strip().lower())
            candidates.append(
                (linked.score, pos if pos >= 0 else len(norm_text), -len(linked.matched_term), canonical)
            )

        # Rank higher confidence first, then earliest occurrence in headline/text.
        candidates.sort(key=lambda item: (-item[0], item[1], item[2], item[3]))
        for _, _, _, canonical in candidates:
            if canonical not in seen:
                seen.add(canonical)
                codes.append(canonical)

    if not codes and fallback_code:
        try:
            canonical = validate_district_code(fallback_code)
            codes.append(canonical)
        except DataValidationError:
            pass

    return codes


def resolve_primary_district_code(
    text: str,
    *,
    explicit_code: Optional[str] = None,
    fallback_code: Optional[str] = None,
) -> Optional[str]:
    """Return the validated explicit district code or the first matched district."""
    if explicit_code:
        return validate_district_code(explicit_code)
    matched = extract_district_codes_from_text(text, fallback_code=fallback_code)
    return matched[0] if matched else None
