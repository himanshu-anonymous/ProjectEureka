"""Published grievance, hoarding and office records for the dashboard, limited to the officer's own area."""

from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException, status

from eureka.api.auth import TokenData, get_current_user
from eureka.public_records import read_dataset
from eureka.public_records.videos import latest_videos

router = APIRouter(prefix="/api/v1/public-records", tags=["Public Records"])


@router.get("")
def get_public_records(current_user: TokenData = Depends(get_current_user)) -> Dict[str, Any]:
    from eureka.copilot.hybrid_retriever import resolve_allowed_districts
    from eureka.copilot.tools import CopilotPrincipal

    allowed, denied = resolve_allowed_districts(CopilotPrincipal(
        username=current_user.username, role=current_user.role,
        district_code=current_user.district_code, division=current_user.division,
    ))
    if denied:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=denied)
    return {
        "departments": read_dataset("grievances_by_department"),
        "district_grievances": read_dataset("grievances_by_district", allowed),
        "hoardings": read_dataset("hoardings", allowed),
        "offices": read_dataset("offices", allowed),
        "accounts": read_dataset("accounts"),
    }


@router.get("/videos")
def get_videos(_user: TokenData = Depends(get_current_user)) -> Dict[str, Any]:
    channels = latest_videos()
    if not channels:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="The official video feeds cannot be reached.")
    return {"channels": channels}
