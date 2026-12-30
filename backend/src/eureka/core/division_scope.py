"""Authorized districts for explicit division claims, shared by the API and Copilot."""

from eureka.core.reference_data import DISTRICTS, DIVISIONS, REVENUE_DIVISIONS


DIVISION_DISTRICT_MAP: dict[str, list[str]] = {}
for code, name, *_ in DIVISIONS:
    districts = [district for district, office, *_ in DISTRICTS if office == code]
    DIVISION_DISTRICT_MAP[code] = districts
    # Shared names refer to revenue divisions. Never union the two memberships.
    DIVISION_DISTRICT_MAP[name] = list(REVENUE_DIVISIONS.get(name, districts))

# Both aliases explicitly cover all seven Konkan districts in the release candidate.
DIVISION_DISTRICT_MAP["DIV-KON"] = list(REVENUE_DIVISIONS["Konkan"])
DIVISION_DISTRICT_MAP["director_konkan"] = list(REVENUE_DIVISIONS["Konkan"])

_CLAIM_KEYS = {claim.lower(): claim for claim in DIVISION_DISTRICT_MAP}


def resolve_division_district_codes(division: str | None) -> list[str]:
    key = _CLAIM_KEYS.get((division or "").strip().lower())
    return list(DIVISION_DISTRICT_MAP[key]) if key else []
