"""Recent news and official releases for the dashboard, limited to the officer's own area.

GET /api/v1/activity counts records. It is not a performance score.
"""

from collections import Counter
from datetime import timedelta
from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException, status

from eureka.core.reference_data import DISTRICTS
from eureka.api.auth import TokenData, get_current_user

router = APIRouter(prefix="/api/v1/activity", tags=["Activity"])

DAYS = 30
HEADLINES = 40


@router.get("")
def get_activity(current_user: TokenData = Depends(get_current_user)) -> Dict[str, Any]:
    from eureka.copilot.hybrid_retriever import resolve_allowed_districts
    from eureka.copilot.news import TONES, recent_news
    from eureka.copilot.records import RecordsOverviewArgs, _today, tool_records_overview
    from eureka.copilot.tools import CopilotPrincipal

    principal = CopilotPrincipal(
        username=current_user.username, role=current_user.role,
        district_code=current_user.district_code, division=current_user.division,
    )
    end = _today()
    start = end - timedelta(days=DAYS - 1)
    releases = tool_records_overview(principal, RecordsOverviewArgs(start=start, end=end))
    if releases.get("error") == "PERMISSION_DENIED":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=releases["message"])
    news = None if "error" in releases else recent_news(principal, start, end)
    if news is None:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Recent records are currently unavailable.")

    data = releases["data"]
    released = {item["district_code"]: item["count"] for item in data["by_district"]}
    reported = Counter(item["district_code"] for item in news)
    tones = Counter((item["district_code"], item["tone"]) for item in news)
    allowed = resolve_allowed_districts(principal)[0]
    headlines = [
        {**{key: item.get(key) for key in ("title", "date", "district_code", "source_url", "outlet", "tone")}, "kind": "news", "verified": item["verified"]}
        for item in news[:HEADLINES]
    ] + [
        {
            "title": hit["title"], "date": hit["date"], "district_code": hit.get("district_code"), "source_url": hit.get("source_url"),
            "outlet": "DGIPR", "tone": None, "kind": "release", "verified": True,
        }
        for hit in data["hits"]
    ]
    return {
        "status": "success", "provenance": "live", "as_of": releases["as_of"], "start": start.isoformat(), "end": end.isoformat(),
        "releases": data["total"], "news": len(news), "unverified": sum(not item["verified"] for item in news),
        "tone": {tone: sum(item["tone"] == tone for item in news) for tone in TONES},
        "districts": [
            {
                "district_code": row[0], "name": row[2], "releases": released.get(row[0], 0), "news": reported[row[0]],
                "negative": tones[(row[0], "negative")], "positive": tones[(row[0], "positive")],
            }
            for row in DISTRICTS if allowed is None or row[0] in allowed
        ],
        "headlines": sorted(headlines, key=lambda item: item["date"], reverse=True)[:HEADLINES],
    }
