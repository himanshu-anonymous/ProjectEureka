"""FastAPI application entry point for Project EUREKA."""

import os
from contextlib import asynccontextmanager
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from typing import Optional

from eureka.api.auth import create_access_token, normalize_division_claim
from eureka.api.jobs_router import router as jobs_router
from eureka.api.reports_router import router as reports_router
from eureka.api.routers import conclusions, graph, health, hermes_router, quad, scoring
from eureka.core.config import get_settings
from eureka.core.neo4j_driver import Neo4jGraphService
from eureka.models.enums import UserRole

settings = get_settings()

production_newspaper = settings.NEWSPAPER_PIPELINE_ENABLED and settings.ENVIRONMENT.strip().lower() in {
    "production", "prod", "staging",
}
if production_newspaper:
    signing_key = settings.JWT_SECRET_KEY.strip()
    default_key = type(settings).model_fields["JWT_SECRET_KEY"].default
    if len(signing_key) < 32 or signing_key == default_key:
        raise RuntimeError("Newspaper deployment requires a private JWT signing secret of at least 32 characters.")


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Startup and shutdown lifecycle management."""
    # Attempt Neo4j constraints initialization
    try:
        Neo4jGraphService.init_constraints()
    except Exception:
        pass
    yield
    # Shutdown
    Neo4jGraphService.close()


app = FastAPI(
    title=settings.PROJECT_NAME,
    description="The DGIPR Maha-Command Center Media Intelligence Engine",
    version="1.0.0",
    lifespan=lifespan,
)

# Production Newspaper browser traffic uses the same-origin MCC proxy. Other
# direct browser clients can be explicitly authorized with configured origins.
allowed_origins = [origin.strip() for origin in settings.CORS_ALLOWED_ORIGINS.split(",") if origin.strip()]
if production_newspaper and "*" in allowed_origins:
    raise RuntimeError("Production Newspaper deployments cannot allow wildcard CORS origins.")
app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins if production_newspaper or allowed_origins else ["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class DevTokenRequest(BaseModel):
    username: str
    role: UserRole
    district_code: Optional[str] = None
    division: Optional[str] = None


@app.post("/api/v1/auth/token", tags=["Auth & RBAC"])
async def generate_dev_token(payload: DevTokenRequest):
    """Generate signed JWT token for command center roles (non-production opt-in only)."""
    env_name = (settings.ENVIRONMENT or "").strip().lower()
    app_env = (getattr(settings, "APP_ENV", "") or os.getenv("APP_ENV", "")).strip().lower()
    is_non_prod = env_name in {"development", "dev", "test", "local"} and app_env not in {
        "production",
        "prod",
        "staging",
    }
    dev_mint_enabled = bool(getattr(settings, "ALLOW_DEV_TOKEN_MINT", False)) or bool(
        getattr(settings, "ENABLE_DEV_TOKEN_ENDPOINT", False)
    )
    if not is_non_prod or not dev_mint_enabled:
        raise HTTPException(status_code=404, detail="Development token issuance is disabled.")

    resolved_division = normalize_division_claim(
        payload.division,
        payload.role,
        district_code=payload.district_code,
        username=payload.username,
    )
    token = create_access_token(
        username=payload.username,
        role=payload.role,
        district_code=payload.district_code,
        division=resolved_division,
    )
    return {
        "access_token": token,
        "token_type": "bearer",
        "username": payload.username,
        "role": payload.role,
        "district_code": payload.district_code,
        "division": resolved_division,
    }


# Include all routers
from eureka.copilot.router import router as copilot_router
from eureka.api.routers.foundation_router import router as foundation_router
from eureka.api.routers.webauthn_router import router as webauthn_router
from eureka.api.routers.transcription_router import router as transcription_router
from eureka.ingestion.print_ocr import router as print_ocr_router
from eureka.api.routers.alerts_router import router as alerts_router
from eureka.api.routers.predictive_router import router as predictive_router
from eureka.api.routers.pipeline_health import router as pipeline_health_router
from eureka.api.routers.activity_router import router as activity_router
from eureka.api.routers.briefs_router import router as briefs_router
from eureka.api.routers.departments_router import router as departments_router
from eureka.api.routers.headline_check_router import router as headline_check_router
from eureka.api.routers.public_records_router import router as public_records_router
from eureka.api.routers.rumour_router import router as rumour_router
from eureka.api.routers.tracking_router import router as tracking_router
from eureka.api.routers.verification_router import router as verification_router

app.include_router(health.router)
app.include_router(quad.router)
app.include_router(conclusions.router)
app.include_router(scoring.router)
app.include_router(graph.router)
app.include_router(reports_router)
app.include_router(jobs_router)
app.include_router(hermes_router.router)
app.include_router(copilot_router)
app.include_router(foundation_router)
app.include_router(webauthn_router)
app.include_router(transcription_router)
app.include_router(print_ocr_router)
app.include_router(alerts_router)
app.include_router(predictive_router)
app.include_router(pipeline_health_router)
app.include_router(verification_router)
app.include_router(rumour_router)
app.include_router(activity_router)
app.include_router(public_records_router)
app.include_router(headline_check_router)
app.include_router(departments_router)
app.include_router(briefs_router)
app.include_router(tracking_router)

if settings.NEWSPAPER_PIPELINE_ENABLED:
    from eureka.newspaper.api_router import router as newspaper_router

    app.include_router(newspaper_router)

