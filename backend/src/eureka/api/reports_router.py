"""FastAPI router for generating live performance reports and composite index calculations via PostgreSQL / SQLite."""

import os
from pathlib import Path
from typing import Any, Dict
from fastapi import APIRouter, HTTPException
import pandas as pd
from sqlalchemy import create_engine

from eureka.core.database import is_sqlite_fallback_allowed

router = APIRouter(prefix="/api/v1/reports", tags=["System Reports"])


def resolve_db_path() -> str:
    """Resolve location of eureka_db.db dynamically."""
    current_dir = os.path.dirname(os.path.abspath(__file__))
    root_dir = os.path.abspath(os.path.join(current_dir, "../../../../"))
    candidates = [
        os.path.join(root_dir, "eureka_db.db"),
        os.path.abspath("eureka_db.db"),
        os.path.join(os.getcwd(), "eureka_db.db"),
    ]
    for candidate in candidates:
        if os.path.exists(candidate):
            return os.path.abspath(candidate)
    return os.path.join(root_dir, "eureka_db.db")


DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://postgres:postgres@127.0.0.1:5432/eureka_db")


def normalize_db_url(url: str) -> str:
    """Ensure standard postgresql:// URLs use installed psycopg2 driver in SQLAlchemy 2.0."""
    if url.startswith("postgresql://") and not url.startswith("postgresql+"):
        return url.replace("postgresql://", "postgresql+psycopg2://", 1)
    return url


@router.get("/district-performance", summary="Generate 100-Point District Leaderboard Report")
def get_district_performance_report() -> Dict[str, Any]:
    active_db_url = normalize_db_url(os.getenv("DATABASE_URL", DATABASE_URL))
    datastore_name = "PostgreSQL (127.0.0.1:5432/eureka_db)"

    query = "SELECT district, event_type, turnaround_time_mins, sentiment_score, crisis_resolved FROM media_events"
    df = None

    try:
        if "sqlite" in active_db_url.lower() and not is_sqlite_fallback_allowed():
            raise HTTPException(
                status_code=503,
                detail="SQLite reporting database is disabled in this environment.",
            )
        engine = create_engine(active_db_url)
        df = pd.read_sql(query, engine)
        if "sqlite" in active_db_url.lower():
            datastore_name = "SQLite embedded (eureka_db.db)"
    except HTTPException:
        raise
    except Exception as pg_err:
        # Fallback to local SQLite ONLY when explicitly allowed in non-production environments
        if not is_sqlite_fallback_allowed():
            raise HTTPException(
                status_code=503,
                detail="Primary database is unavailable; SQLite fallback is disabled.",
            ) from pg_err
        db_path = resolve_db_path()
        if os.path.exists(db_path):
            sqlite_url = f"sqlite:///{Path(db_path).as_posix()}"
            engine = create_engine(sqlite_url)
            df = pd.read_sql(query, engine)
            datastore_name = "SQLite embedded (eureka_db.db)"
        else:
            raise HTTPException(
                status_code=500,
                detail=f"Database connection error: {str(pg_err)}",
            )

    if df is None or df.empty:
        raise HTTPException(status_code=404, detail="Table 'media_events' is empty or not seeded.")

    try:
        report_data = []
        for district, group in df.groupby("district"):
            total_releases = len(group[group["event_type"] == "Press Release"])
            avg_tat = float(group["turnaround_time_mins"].mean())
            net_sentiment = float(group["sentiment_score"].mean())

            crisis_tickets = group[group["event_type"] == "Fact-Check Ticket"]
            resolved_ratio = (
                float(crisis_tickets["crisis_resolved"].sum() / len(crisis_tickets))
                if len(crisis_tickets) > 0
                else 1.0
            )

            # 100-Point Composite Metric Calculations (TAT removed per meeting changes):
            # 1. Volume: min(35, (total_releases / 300) * 35)
            volume_score = min(35.0, (total_releases / 300.0) * 35.0)

            # 2. Media Sentiment: ((NSI + 1.0) / 2) * 35
            sentiment_score = ((net_sentiment + 1.0) / 2.0) * 35.0

            # 3. Crisis Containment SLA: (Rumors Refuted / Total Rumors) * 30
            crisis_score = resolved_ratio * 30.0

            total_index = volume_score + sentiment_score + crisis_score

            report_data.append({
                "district": district,
                "raw_metrics": {
                    "total_releases": total_releases,
                    "net_sentiment": round(net_sentiment, 3),
                    "crisis_resolution_rate": f"{round(resolved_ratio * 100, 1)}%",
                },
                "pillar_scores": {
                    "volume": round(volume_score, 2),
                    "sentiment": round(sentiment_score, 2),
                    "crisis_sla": round(crisis_score, 2),
                },
                "total_index": round(total_index, 2),
            })

        report_data.sort(key=lambda x: x["total_index"], reverse=True)
        return {
            "status": "success",
            "datastore": datastore_name,
            "evaluated_rows": len(df),
            "leaderboard": report_data,
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
