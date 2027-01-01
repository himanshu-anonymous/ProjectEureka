"""Feature-scoped authorization policy for the Newspaper subsystem (Phase 4D.3).

Design invariants:
- Reuses Project EUREKA's existing `UserRole` enum and `TokenData` principal shape read-only.
- Does NOT introduce a new auth system, JWT handler, user table, or duplicate role hierarchy.
- Fails closed (deny by default) for missing principals, unknown roles, out-of-scope districts,
  and any permission not explicitly established by approved DGIPR policy.
- Prevents non-admin callers from enabling `include_mock`, reading internal worker diagnostics,
  or bypassing edition/page ownership boundaries.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from enum import Enum
from typing import Any, Dict, FrozenSet, Mapping, Optional, Tuple

from eureka.core.reference_data import DISTRICTS, DISTRICT_ALIASES
from eureka.models.enums import UserRole
from eureka.newspaper.models import NewspaperEdition, NewspaperPage


class NewspaperOperation(str, Enum):
    """Explicit Newspaper feature operations evaluated before service execution."""

    LIST_PUBLICATIONS = "LIST_PUBLICATIONS"
    LIST_EDITIONS = "LIST_EDITIONS"
    VIEW_PAGE = "VIEW_PAGE"
    READ_OCR_TEXT = "READ_OCR_TEXT"
    SEARCH_CONTENT = "SEARCH_CONTENT"
    ACCESS_PAGE_IMAGE = "ACCESS_PAGE_IMAGE"
    UPLOAD_EDITION = "UPLOAD_EDITION"
    VIEW_PROCESSING_STATUS = "VIEW_PROCESSING_STATUS"
    RETRY_FAILED_PAGE = "RETRY_FAILED_PAGE"
    ADMIN_INGESTION = "ADMIN_INGESTION"


class NewspaperAuthError(PermissionError):
    """Base error for Newspaper feature authorization failures."""

    error_code: str = "FORBIDDEN"


class NewspaperAuthenticationRequiredError(NewspaperAuthError):
    """Raised when no valid authenticated principal is supplied to a protected operation."""

    error_code: str = "UNAUTHORIZED"


class NewspaperAuthorizationError(NewspaperAuthError):
    """Raised when an authenticated principal lacks permission or scope for a resource."""

    error_code: str = "FORBIDDEN"


@dataclass(frozen=True)
class NewspaperPrincipal:
    """Immutable view of Project EUREKA's existing authenticated principal (`TokenData`)."""

    username: str
    role: UserRole
    district_code: Optional[str] = None

    @property
    def is_state_admin(self) -> bool:
        return self.role == UserRole.DG_STATE_ADMIN

    @property
    def normalized_district(self) -> Optional[str]:
        if self.district_code is None:
            return None
        cleaned = _normalize_scope_token(self.district_code)
        return cleaned or None


_SCOPE_CLEAN_RE = re.compile(r"[^a-z0-9]+")


def _normalize_scope_token(raw: str) -> str:
    return _SCOPE_CLEAN_RE.sub("-", (raw or "").strip().lower()).strip("-")


# Build authoritative lookup strictly from EUREKA's shared 36-district reference registry.
_CANONICAL_DISTRICT_CODES: FrozenSet[str] = frozenset(d[0].upper() for d in DISTRICTS)
_CANONICAL_DISTRICT_BY_TOKEN: Dict[str, str] = {}
for _dcode, _div, _name_en, _name_mr, _former_en in DISTRICTS:
    _canon = _dcode.upper()
    for _tok in (_normalize_scope_token(_canon), _normalize_scope_token(_name_en), _name_mr.strip()):
        if _tok:
            _CANONICAL_DISTRICT_BY_TOKEN[_tok] = _canon
    if _former_en:
        _ftok = _normalize_scope_token(_former_en)
        if _ftok:
            _CANONICAL_DISTRICT_BY_TOKEN[_ftok] = _canon
for _alias, _acode, _alang, _anote in DISTRICT_ALIASES:
    _canon = _acode.upper()
    _atok = _normalize_scope_token(_alias)
    if _atok:
        _CANONICAL_DISTRICT_BY_TOKEN[_atok] = _canon
    _araw = _alias.strip()
    if _araw:
        _CANONICAL_DISTRICT_BY_TOKEN[_araw] = _canon


def resolve_canonical_district_code(raw: Optional[str]) -> Optional[str]:
    """Resolve an EUREKA canonical district code (`MH-01..MH-36`) or exact alias fail-closed.

    Never performs fuzzy matching or prefix truncation (so `mumbai-suburban` [`MH-02`] is never
    conflated with `mumbai-city` [`MH-01`]).
    """
    if not isinstance(raw, str):
        return None
    stripped = raw.strip()
    if not stripped:
        return None
    upper = stripped.upper()
    if upper in _CANONICAL_DISTRICT_CODES:
        return upper
    if stripped in _CANONICAL_DISTRICT_BY_TOKEN:
        return _CANONICAL_DISTRICT_BY_TOKEN[stripped]
    norm = _normalize_scope_token(stripped)
    if not norm:
        return None
    if norm in _CANONICAL_DISTRICT_BY_TOKEN:
        return _CANONICAL_DISTRICT_BY_TOKEN[norm]
    # Exact `<district>-city` edition convention only (e.g. `mumbai-city` -> `MH-01`, `pune-city` -> `MH-07`).
    if norm.endswith("-city"):
        stem = norm[: -len("-city")].strip("-")
        if stem and stem in _CANONICAL_DISTRICT_BY_TOKEN:
            return _CANONICAL_DISTRICT_BY_TOKEN[stem]
    return None


# Conservative fail-closed RBAC matrix grounded strictly in existing UserRole values.
# Unestablished write/retry/admin grants for district roles are DENIED pending DGIPR sign-off.
ROLE_OPERATION_MATRIX: Mapping[UserRole, FrozenSet[NewspaperOperation]] = {
    UserRole.DG_STATE_ADMIN: frozenset(NewspaperOperation),
    UserRole.DISTRICT_COLLECTOR: frozenset(
        {
            NewspaperOperation.LIST_PUBLICATIONS,
            NewspaperOperation.LIST_EDITIONS,
            NewspaperOperation.VIEW_PAGE,
            NewspaperOperation.READ_OCR_TEXT,
            NewspaperOperation.SEARCH_CONTENT,
            NewspaperOperation.ACCESS_PAGE_IMAGE,
            NewspaperOperation.VIEW_PROCESSING_STATUS,
        }
    ),
    UserRole.DIO_DESK: frozenset(
        {
            NewspaperOperation.LIST_PUBLICATIONS,
            NewspaperOperation.LIST_EDITIONS,
            NewspaperOperation.VIEW_PAGE,
            NewspaperOperation.READ_OCR_TEXT,
            NewspaperOperation.SEARCH_CONTENT,
            NewspaperOperation.ACCESS_PAGE_IMAGE,
            NewspaperOperation.VIEW_PROCESSING_STATUS,
        }
    ),
}

# Operations explicitly awaiting DGIPR business approval for non-admin roles.
PENDING_BUSINESS_APPROVAL_PERMISSIONS: Mapping[str, Tuple[str, ...]] = {
    UserRole.DISTRICT_COLLECTOR.value: (
        NewspaperOperation.UPLOAD_EDITION.value,
        NewspaperOperation.RETRY_FAILED_PAGE.value,
        "statewide_multi_district_read_scope",
    ),
    UserRole.DIO_DESK.value: (
        NewspaperOperation.UPLOAD_EDITION.value,
        NewspaperOperation.RETRY_FAILED_PAGE.value,
        "statewide_multi_district_read_scope",
    ),
}

_STATE_WIDE_OPERATIONS = frozenset(
    {
        NewspaperOperation.LIST_PUBLICATIONS,
        NewspaperOperation.UPLOAD_EDITION,
        NewspaperOperation.ADMIN_INGESTION,
    }
)


def adapt_principal(principal: Any) -> NewspaperPrincipal:
    """Adapt an existing `TokenData` or `NewspaperPrincipal` object fail-closed.

    Rejects `None`, empty usernames, and unknown/unsupported role strings without creating tokens
    or altering shared authentication logic.
    """
    if principal is None:
        raise NewspaperAuthenticationRequiredError("Authenticated principal is required.")

    if isinstance(principal, NewspaperPrincipal):
        if not principal.username or not principal.username.strip():
            raise NewspaperAuthenticationRequiredError("Authenticated principal missing username.")
        if not isinstance(principal.role, UserRole):
            raise NewspaperAuthorizationError(f"Unsupported role: {principal.role!r}.")
        return principal

    raw_username = getattr(principal, "username", None)
    raw_role = getattr(principal, "role", None)
    raw_district = getattr(principal, "district_code", None)

    if not isinstance(raw_username, str) or not raw_username.strip():
        raise NewspaperAuthenticationRequiredError("Authenticated principal missing username.")

    if isinstance(raw_role, UserRole):
        role = raw_role
    elif isinstance(raw_role, str):
        try:
            role = UserRole(raw_role)
        except ValueError as exc:
            raise NewspaperAuthorizationError(f"Unsupported role: {raw_role!r}.") from exc
    else:
        raise NewspaperAuthorizationError(f"Unsupported role type: {type(raw_role).__name__}.")

    if raw_district is not None and not isinstance(raw_district, str):
        raise NewspaperAuthorizationError("Invalid district_code claim on principal.")

    return NewspaperPrincipal(
        username=raw_username.strip(),
        role=role,
        district_code=raw_district.strip() if isinstance(raw_district, str) and raw_district.strip() else None,
    )


def authorize_operation(principal: Any, operation: NewspaperOperation) -> NewspaperPrincipal:
    """Verify principal authentication and role-level permission for a Newspaper operation."""
    actor = adapt_principal(principal)
    allowed = ROLE_OPERATION_MATRIX.get(actor.role, frozenset())
    if operation not in allowed:
        raise NewspaperAuthorizationError(
            f"Role '{actor.role.value}' is not authorized for operation '{operation.value}'."
        )
    return actor


def can_include_mock(principal: Any) -> bool:
    """Return True only if principal holds ADMIN_INGESTION permission."""
    try:
        authorize_operation(principal, NewspaperOperation.ADMIN_INGESTION)
        return True
    except NewspaperAuthError:
        return False


def can_view_internal_diagnostics(principal: Any) -> bool:
    """Internal worker/pipeline diagnostics are strictly restricted to DG State Admin."""
    return can_include_mock(principal)


def extract_edition_district_tokens(
    edition_code: str,
    metadata_json: Optional[Mapping[str, Any]] = None,
) -> FrozenSet[str]:
    """Resolve canonical `MH-01..MH-36` district codes strictly for an edition (fail-closed).

    If explicit `metadata_json.district_code` or `district_codes` is present, ONLY those explicit
    canonical values are honored (never widened by `edition_code`). Otherwise resolves exact
    canonical `edition_code` only.
    """
    explicit_present = False
    resolved = set()
    if metadata_json:
        explicit = metadata_json.get("district_code")
        if explicit is not None:
            explicit_present = True
            canon = resolve_canonical_district_code(explicit if isinstance(explicit, str) else None)
            if canon:
                resolved.add(canon)
        explicit_list = metadata_json.get("district_codes")
        if explicit_list is not None:
            explicit_present = True
            if isinstance(explicit_list, (list, tuple, set)):
                for item in explicit_list:
                    canon = resolve_canonical_district_code(item if isinstance(item, str) else None)
                    if canon:
                        resolved.add(canon)
    if explicit_present:
        return frozenset(resolved)

    ed_canon = resolve_canonical_district_code(edition_code)
    return frozenset({ed_canon}) if ed_canon else frozenset()


def is_edition_in_principal_scope(
    principal: Any,
    *,
    edition_code: str,
    metadata_json: Optional[Mapping[str, Any]] = None,
) -> bool:
    """Check whether an edition falls within the principal's approved canonical district scope."""
    actor = adapt_principal(principal)
    if actor.is_state_admin:
        return True
    principal_canon = resolve_canonical_district_code(actor.district_code)
    if not principal_canon:
        # Fail closed when a district-scoped role lacks a valid canonical district_code claim.
        return False
    ed_canons = extract_edition_district_tokens(edition_code, metadata_json)
    return principal_canon in ed_canons


def authorize_edition_access(
    principal: Any,
    operation: NewspaperOperation,
    edition: NewspaperEdition,
) -> NewspaperPrincipal:
    """Enforce both role permission and district scope against a NewspaperEdition."""
    actor = authorize_operation(principal, operation)
    if operation in _STATE_WIDE_OPERATIONS and actor.is_state_admin:
        return actor
    if not is_edition_in_principal_scope(
        actor,
        edition_code=edition.edition_code,
        metadata_json=edition.metadata_json,
    ):
        raise NewspaperAuthorizationError(
            f"Edition '{edition.edition_code}' is outside principal district scope."
        )
    return actor


def assert_page_belongs_to_edition(page: NewspaperPage, expected_edition_id: uuid.UUID) -> None:
    """Reject cross-edition page identifier mismatch attempts."""
    if page.edition_id != expected_edition_id:
        raise NewspaperAuthorizationError("Requested page does not belong to the specified edition.")


def authorize_page_access(
    principal: Any,
    operation: NewspaperOperation,
    edition: NewspaperEdition,
    page: NewspaperPage,
) -> NewspaperPrincipal:
    """Enforce role permission, edition scope, and edition/page consistency."""
    actor = authorize_edition_access(principal, operation, edition)
    assert_page_belongs_to_edition(page, edition.id)
    return actor


def build_district_scope_filter_codes(principal: Any) -> Optional[str]:
    """Return canonical `MH-XX` district code for scoped DB filtering, or None for state-wide admin.

    Raises NewspaperAuthorizationError if a district-scoped principal has no valid canonical district.
    """
    actor = adapt_principal(principal)
    if actor.is_state_admin:
        return None
    canon = resolve_canonical_district_code(actor.district_code)
    if not canon:
        raise NewspaperAuthorizationError(
            f"Role '{actor.role.value}' requires a valid canonical district_code claim for scoped queries."
        )
    return canon


def sanitize_error_detail(message: str, *, max_len: int = 240) -> str:
    """Strip filesystem path fragments, tracebacks, and excessive detail from user-facing errors."""
    raw = (message or "").replace("\r", " ").replace("\n", " ").strip()
    # Mask POSIX/Windows absolute path-like segments.
    raw = re.sub(r"[A-Za-z]:\\[^\s'\"]+", "[path]", raw)
    raw = re.sub(r"(/(?:var|tmp|home|kaggle|app|etc|usr|opt)/[^\s'\"]+)", "[path]", raw)
    if len(raw) > max_len:
        raw = raw[: max_len - 3].rstrip() + "..."
    return raw


def describe_authorization_matrix() -> Dict[str, Any]:
    """Return a structured summary of the Newspaper authorization matrix for documentation/tests."""
    return {
        "roles": {
            role.value: sorted(op.value for op in ops)
            for role, ops in ROLE_OPERATION_MATRIX.items()
        },
        "pending_business_approval": {
            role_name: list(items)
            for role_name, items in PENDING_BUSINESS_APPROVAL_PERMISSIONS.items()
        },
    }
