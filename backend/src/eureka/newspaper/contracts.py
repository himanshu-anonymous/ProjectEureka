"""Source-neutral acquisition contracts for the Newspaper subsystem (Phase 3)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Dict, FrozenSet, Mapping, Optional, Tuple

CODE_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")

# Canonical publication identities matching MCC NewspaperScreen.tsx.
# Hindi sister edition `lokmat_samachar` stays strictly separate from Marathi `lokmat`.
CANONICAL_PUBLICATION_CODES: FrozenSet[str] = frozenset(
    {
        "lokmat",
        "loksatta",
        "sakal",
        "maharashtratimes",
        "lokmat_samachar",
    }
)
PUBLICATION_CODE_ALIASES: Mapping[str, str] = {
    "lokmat": "lokmat",
    "lokmat_marathi": "lokmat",
    "lokmat-marathi": "lokmat",
    "loksatta": "loksatta",
    "sakal": "sakal",
    "maharashtratimes": "maharashtratimes",
    "maharashtra_times": "maharashtratimes",
    "maharashtra-times": "maharashtratimes",
    "lokmat_samachar": "lokmat_samachar",
    "lokmat-samachar": "lokmat_samachar",
}


class ContractValidationError(ValueError):
    """Raised when an EditionBundle or PageInventoryItem violates contract invariants."""


def resolve_publication_code(raw_code: Optional[str], *, strict: bool = False) -> str:
    """Resolve approved publication code aliases to a single canonical slug.

    When `strict=True` (HTTP upload API boundary), unknown or ambiguous identifiers fail closed.
    When `strict=False` (internal synthetic tests), valid slugs outside the alias table pass through.
    """
    if not isinstance(raw_code, str) or not raw_code.strip():
        raise ContractValidationError("publication_code cannot be empty.")
    norm = raw_code.strip().lower()
    if norm in PUBLICATION_CODE_ALIASES:
        return PUBLICATION_CODE_ALIASES[norm]
    if strict:
        allowed = ", ".join(sorted(CANONICAL_PUBLICATION_CODES))
        raise ContractValidationError(
            f"Unknown or unsupported publication_code {raw_code!r}. Allowed canonical values: {allowed}."
        )
    if not CODE_SLUG_RE.match(norm):
        raise ContractValidationError(f"Invalid publication_code: {raw_code!r}")
    return norm


@dataclass(frozen=True)
class PageInventoryItem:
    """Normalized page entry discovered inside an uploaded PDF or ZIP bundle."""

    page_number: int
    filename: str
    extension: str
    size_bytes: int
    sha256: str
    payload: Optional[bytes] = None

    def __post_init__(self) -> None:
        if self.page_number < 1:
            raise ContractValidationError(f"page_number must be >= 1, got {self.page_number}.")
        if self.size_bytes < 0:
            raise ContractValidationError(f"size_bytes must be non-negative, got {self.size_bytes}.")
        if not SHA256_RE.match(self.sha256):
            raise ContractValidationError("PageInventoryItem.sha256 must be 64 lowercase hex characters.")


@dataclass(frozen=True)
class EditionBundle:
    """Source-neutral normalized representation of one acquired newspaper edition."""

    publication_code: str
    publication_name: str
    edition_code: str
    publish_date: date
    source_type: str
    original_filename: str
    original_extension: str
    original_payload: bytes
    original_sha256: str
    expected_page_count: int
    page_inventory: Tuple[PageInventoryItem, ...]
    source_reference: Optional[str] = None
    metadata: Dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        pub = resolve_publication_code(self.publication_code, strict=False)
        object.__setattr__(self, "publication_code", pub)
        ed = (self.edition_code or "").strip().lower()
        if not CODE_SLUG_RE.match(pub):
            raise ContractValidationError(f"Invalid publication_code: {self.publication_code!r}")
        if not (self.publication_name or "").strip():
            raise ContractValidationError("publication_name cannot be empty.")
        if not CODE_SLUG_RE.match(ed):
            raise ContractValidationError(f"Invalid edition_code: {self.edition_code!r}")
        if not (self.source_type or "").strip():
            raise ContractValidationError("source_type cannot be empty.")
        if not self.original_payload:
            raise ContractValidationError("original_payload cannot be empty.")
        if not SHA256_RE.match(self.original_sha256):
            raise ContractValidationError("original_sha256 must be 64 lowercase hex characters.")
        if self.expected_page_count < 1:
            raise ContractValidationError(
                f"expected_page_count must be >= 1, got {self.expected_page_count}."
            )
        if len(self.page_inventory) != self.expected_page_count:
            raise ContractValidationError(
                f"page_inventory length ({len(self.page_inventory)}) does not match "
                f"expected_page_count ({self.expected_page_count})."
            )
        expected_nums = list(range(1, self.expected_page_count + 1))
        actual_nums = [item.page_number for item in self.page_inventory]
        if actual_nums != expected_nums:
            raise ContractValidationError(
                f"page_inventory page numbers must be contiguous 1..N, got {actual_nums}."
            )
