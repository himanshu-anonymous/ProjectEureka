"""Multi-channel ingestion package for Project EUREKA (RSS, Print OCR, Whisper STT)."""

from eureka.ingestion.district_tagger import (
    extract_district_codes_from_text,
    resolve_primary_district_code,
)

__all__ = [
    "extract_district_codes_from_text",
    "resolve_primary_district_code",
]
