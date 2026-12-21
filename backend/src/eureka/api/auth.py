"""JWT Authentication and Role-Based Access Control (RBAC) Middleware.

Strictly enforces DGIPR Command Center roles:
- 'DG State Admin'
- 'Division Head'
- 'District Collector'
- 'DIO Desk'
"""

from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Set
from fastapi import Depends, HTTPException, Security, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jose import JWTError, jwt
from passlib.context import CryptContext
from pydantic import BaseModel

from eureka.core.config import get_settings
from eureka.core.reference_data import (
    DISTRICTS,
    DIVISIONS,
    REVENUE_DIVISIONS,
    validate_district_code,
)
from eureka.models.enums import UserRole

settings = get_settings()
pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")
security_bearer = HTTPBearer(auto_error=True)

_ROLE_ALIAS_MAP: Dict[str, UserRole] = {
    "dg state admin": UserRole.DG_STATE_ADMIN,
    "dg_state_admin": UserRole.DG_STATE_ADMIN,
    "dg_admin": UserRole.DG_STATE_ADMIN,
    "admin": UserRole.DG_STATE_ADMIN,
    "role_state_admin": UserRole.DG_STATE_ADMIN,
    "state_admin": UserRole.DG_STATE_ADMIN,
    "division head": UserRole.DIVISION_HEAD,
    "division_head": UserRole.DIVISION_HEAD,
    "director_konkan": UserRole.DIVISION_HEAD,
    "divisional deputy director": UserRole.DIVISION_HEAD,
    "district collector": UserRole.DISTRICT_COLLECTOR,
    "district_collector": UserRole.DISTRICT_COLLECTOR,
    "role_district_collector": UserRole.DISTRICT_COLLECTOR,
    "collector": UserRole.DISTRICT_COLLECTOR,
    "dio desk": UserRole.DIO_DESK,
    "dio_desk": UserRole.DIO_DESK,
    "operator": UserRole.DIO_DESK,
    "operator_konkan": UserRole.DIO_DESK,
}

_DIVISION_DISTRICTS: Dict[str, Set[str]] = {}
for _div_code, _div_name, _div_mr, _hq, _lbl in DIVISIONS:
    _codes = {d[0] for d in DISTRICTS if d[1] == _div_code}
    _DIVISION_DISTRICTS[_div_code.lower()] = set(_codes)
    _DIVISION_DISTRICTS[_div_name.lower()] = set(_codes)
for _rev_name, _rev_codes in REVENUE_DIVISIONS.items():
    _DIVISION_DISTRICTS.setdefault(_rev_name.lower(), set()).update(_rev_codes)
_DIVISION_DISTRICTS.setdefault("div-kon", set()).update({"MH-01", "MH-02", "MH-12"})
_DIVISION_DISTRICTS.setdefault("konkan", set()).update({"MH-01", "MH-02", "MH-12"})
_DIVISION_DISTRICTS["director_konkan"] = set(_DIVISION_DISTRICTS["konkan"])

_DISTRICT_TO_REVENUE_DIVISION: Dict[str, str] = {
    code: rev_name
    for rev_name, codes in REVENUE_DIVISIONS.items()
    for code in codes
}

_DIVISION_CANONICAL_NAMES: Dict[str, str] = {}
for _div_code, _div_name, *_rest in DIVISIONS:
    _DIVISION_CANONICAL_NAMES[_div_code.lower()] = _div_name
    _DIVISION_CANONICAL_NAMES[_div_name.lower()] = _div_name
for _rev_name in REVENUE_DIVISIONS:
    _DIVISION_CANONICAL_NAMES[_rev_name.lower()] = _rev_name
_DIVISION_CANONICAL_NAMES["director_konkan"] = "Konkan"


def resolve_division_district_codes(division: Optional[str]) -> List[str]:
    """Return ordered canonical MH-XX district codes belonging to a division claim."""
    div_key = (division or "").strip().lower()
    if not div_key:
        return []
    allowed = _DIVISION_DISTRICTS.get(div_key)
    if not allowed:
        return []
    return [d[0] for d in DISTRICTS if d[0] in allowed]


def normalize_division_claim(
    division: Optional[str],
    role: UserRole,
    district_code: Optional[str] = None,
    username: Optional[str] = None,
) -> Optional[str]:
    """Normalize or infer a canonical division claim for division-scoped tokens."""
    raw = (division or "").strip()
    if raw and raw.lower() not in {"all", "all maharashtra", "maharashtra"}:
        canonical = _DIVISION_CANONICAL_NAMES.get(raw.lower())
        if canonical:
            return canonical
        return raw
    if role != UserRole.DIVISION_HEAD:
        return None
    if district_code:
        try:
            code = validate_district_code(district_code)
            if code in _DISTRICT_TO_REVENUE_DIVISION:
                return _DISTRICT_TO_REVENUE_DIVISION[code]
        except Exception:
            pass
    uname = (username or "").strip().lower()
    for key, canonical in _DIVISION_CANONICAL_NAMES.items():
        if key in uname:
            return canonical
    return None


def parse_user_role(role_str: str) -> UserRole:
    """Parse canonical or alias role claim into UserRole enum."""
    try:
        return UserRole(role_str)
    except ValueError:
        normalized = str(role_str or "").strip().lower()
        if normalized in _ROLE_ALIAS_MAP:
            return _ROLE_ALIAS_MAP[normalized]
        raise ValueError(f"Unsupported role: '{role_str}'")


class TokenData(BaseModel):
    username: str
    role: UserRole
    district_code: Optional[str] = None
    division: Optional[str] = None


def create_access_token(
    username: str,
    role: UserRole,
    district_code: Optional[str] = None,
    expires_delta: Optional[timedelta] = None,
    division: Optional[str] = None,
) -> str:
    """Create signed HS256 JWT access token with role and optional district/division scope."""
    expire = datetime.now(timezone.utc) + (
        expires_delta or timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)
    )
    to_encode = {
        "sub": username,
        "role": role.value if hasattr(role, "value") else str(role),
        "district_code": district_code,
        "division": division,
        "exp": expire,
    }
    return jwt.encode(to_encode, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)


def get_current_user(
    credentials: HTTPAuthorizationCredentials = Security(security_bearer),
) -> TokenData:
    """Validate bearer token and extract authenticated user context."""
    token = credentials.credentials
    try:
        payload = jwt.decode(
            token,
            settings.JWT_SECRET_KEY,
            algorithms=[settings.JWT_ALGORITHM],
        )
        username: str = payload.get("sub")
        role_str: str = payload.get("role")
        district_code: Optional[str] = payload.get("district_code")
        division: Optional[str] = payload.get("division")

        if username is None or role_str is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Token missing subject or role claims",
                headers={"WWW-Authenticate": "Bearer"},
            )

        try:
            role = parse_user_role(role_str)
        except ValueError:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Unauthorized role: '{role_str}'",
            )

        return TokenData(username=username, role=role, district_code=district_code, division=division)

    except JWTError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Could not validate credentials: {str(exc)}",
            headers={"WWW-Authenticate": "Bearer"},
        )


def require_roles(allowed_roles: List[UserRole]):
    """FastAPI dependency factory enforcing strict RBAC authorization."""

    def role_checker(current_user: TokenData = Depends(get_current_user)) -> TokenData:
        if current_user.role not in allowed_roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=(
                    f"Access forbidden: User role '{current_user.role.value}' is not authorized. "
                    f"Required one of: {[r.value for r in allowed_roles]}"
                ),
            )
        return current_user

    return role_checker


def enforce_district_scope(user: TokenData, district_code: str) -> str:
    """Return a canonical district code or reject users outside their explicit scope."""
    assigned = None
    if user.role in (UserRole.DISTRICT_COLLECTOR, UserRole.DIO_DESK):
        if not user.district_code:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="District-scoped role is missing its district claim.",
            )
        try:
            assigned = validate_district_code(user.district_code)
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="District-scoped role has an invalid district claim.",
            ) from exc

    try:
        requested = validate_district_code(district_code)
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc

    if user.role == UserRole.DG_STATE_ADMIN:
        return requested

    if user.role == UserRole.DIVISION_HEAD:
        div_key = (user.division or "").strip().lower()
        allowed = _DIVISION_DISTRICTS.get(div_key)
        if not allowed or requested not in allowed:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"RBAC Scope Violation: District access is restricted to division '{user.division or 'unassigned'}'.",
            )
        return requested

    if user.role not in (UserRole.DISTRICT_COLLECTOR, UserRole.DIO_DESK):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Role has no district access.")
    if requested != assigned:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"RBAC Scope Violation: District access is restricted to '{assigned}'.",
        )
    return requested
