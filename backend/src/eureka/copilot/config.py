"""Open UI Copilot Configuration & Key Isolation Layer.

MANDATORY ISOLATION RULE:
Only eureka/copilot/ may read OPENUI_COPILOT_GEMINI_API_KEY and THESYS_API_KEY.
No other module in the codebase may inspect or reference these environment variables.
"""

import os
import logging
from functools import lru_cache
from typing import Optional, Dict, Any
from pydantic import Field, AliasChoices, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

logger = logging.getLogger("eureka.copilot.config")
DEFAULT_COPILOT_SECRET_SALT = "eureka_copilot_pseudonymization_salt_2026"


class CopilotSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", "backend/.env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    COPILOT_ENABLED: bool = Field(default=False, description="Master feature toggle for Open UI Copilot")
    COPILOT_NORMALIZER_ENABLED: bool = Field(
        default=True, description="Correct typos and read Hinglish or Roman Marathi before an answer is chosen",
    )
    COPILOT_UI_ENGINE: str = Field(
        default="deterministic",
        description="Generative UI engine: 'deterministic' (ViewSpec) or 'c1' (Thesys C1)",
    )
    COPILOT_MODEL: str = Field(
        default="models/gemma-4-26b-a4b-it",
        validation_alias=AliasChoices("COPILOT_MODEL", "GEMMA_MODEL_ID"),
        description="Google Gemma model identifier"
    )
    C1_MODEL_ID: str = Field(
        default="c1-20250416",
        description="Thesys C1 model ID (verified stable)",
    )
    C1_BASE_URL: str = Field(
        default="https://api.thesys.dev/v1/embed",
        description="Thesys C1 OpenAI-compatible endpoint",
    )
    COPILOT_EMBED_MODEL: str = Field(default="thesys-embed", description="Thesys embedding model identifier")
    COPILOT_EMBEDDER_BACKEND: str = Field(
        default="auto",
        description="Evidence embedder backend: 'local_onnx', 'thesys', or 'auto' (local_onnx when THESYS_API_KEY is absent).",
    )
    EMBEDDINGS_MODEL_DIR: str = Field(
        default="/models/embeddings",
        description="Directory containing local ONNX multilingual-e5-base model artifacts.",
    )
    COPILOT_MEMORY_ENABLED: bool = Field(default=False, description="Enable long-term user memory")
    COPILOT_MEMORY_BACKEND: str = Field(
        default="auto",
        description="Memory backend: 'sqlite', 'mem0', or 'auto' (prefers RBAC-partitioned SQLite when configured).",
    )
    COPILOT_MEMORY_SQLITE_PATH: str = Field(
        default="artifacts/nirdeshak_memory.sqlite",
        description="Path to thread-safe RBAC-partitioned SQLite memory store",
    )
    COPILOT_EVIDENCE_INDEX_ENABLED: bool = Field(
        default=False,
        description="Enable the separate Qdrant index for verified evidence.",
    )
    COPILOT_USE_CELERY_RERANKER: bool = Field(
        default=True,
        description="Enable Celery ml_inference queue dispatch for CPU ONNX cross-encoder reranking (gracefully falls back to RRF when unavailable).",
    )
    COPILOT_RERANKER_MIN_SCORE: float = Field(
        default=0.30,
        ge=0.0,
        le=1.0,
        description="Minimum ONNX cross-encoder reranker score required to retain retrieved candidates.",
    )
    COPILOT_LOCAL_LLM_URL: Optional[str] = Field(
        default=None,
        description="OpenAI-compatible base URL for sovereign local LLM (e.g. http://eureka_llm:8000/v1)",
    )
    COPILOT_LOCAL_LLM_MODEL: str = Field(
        default="nirdeshak-local",
        description="Model identifier for sovereign local LLM /chat/completions endpoint",
    )
    ENVIRONMENT: str = Field(default_factory=lambda: os.getenv("ENVIRONMENT", "development"))
    APP_ENV: str = Field(default_factory=lambda: os.getenv("APP_ENV", ""))
    
    QDRANT_URL: str = Field(default="http://localhost:6333", description="Qdrant vector store endpoint")
    QDRANT_API_KEY: Optional[str] = Field(default=None, description="Qdrant API key if secured")
    
    # Isolated keys - only read within eureka/copilot/
    OPENUI_COPILOT_GEMINI_API_KEY: Optional[str] = Field(
        default=None,
        description="Google AI Studio API key dedicated for Open UI Copilot",
    )
    THESYS_API_KEY: Optional[str] = Field(
        default=None,
        description="Thesys API key for OpenAI-compatible embedding service",
    )
    
    COPILOT_KILL_SWITCH: bool = Field(default=False, description="Emergency kill switch to halt copilot queries")
    COPILOT_RATE_LIMIT_USER_PER_MIN: int = Field(default=10, description="Per-user query rate cap per minute")
    COPILOT_RATE_LIMIT_GLOBAL_PER_MIN: int = Field(default=60, description="Global copilot query rate cap per minute")
    COPILOT_MAX_OUTPUT_TOKENS: int = Field(default=4096, description="Maximum token cap per model generation")
    COPILOT_TIMEOUT_SECONDS: float = Field(default=25.0, description="Network timeout for LLM calls")
    COPILOT_MEMORY_TIMEOUT_MS: int = Field(default=800, description="Fail-open search timeout for Mem0")
    COPILOT_MEMORY_TTL_DAYS: int = Field(default=90, description="Retention TTL for user presentation preferences")
    COPILOT_TRAJECTORY_LOG_ENABLED: bool = Field(
        default=False,
        description="Opt-in PII-scrubbed RSI trajectory JSONL logger",
    )
    COPILOT_TRAJECTORY_LOG_PATH: Optional[str] = Field(
        default=None,
        description="Optional path for copilot trajectory JSONL logs",
    )
    COPILOT_SECRET_SALT: str = Field(
        default=DEFAULT_COPILOT_SECRET_SALT,
        description="Salt for user ID HMAC pseudonymization",
    )

    @model_validator(mode="after")
    def disable_memory_with_default_production_salt(self) -> "CopilotSettings":
        environments = {
            value.strip().lower() for value in (self.ENVIRONMENT, self.APP_ENV) if value
        }
        if (
            self.COPILOT_MEMORY_ENABLED
            and environments.intersection({"production", "prod", "staging"})
            and self.COPILOT_SECRET_SALT.strip() == DEFAULT_COPILOT_SECRET_SALT
        ):
            logger.warning(
                "COPILOT_MEMORY_ENABLED was disabled: production/staging requires a non-default COPILOT_SECRET_SALT."
            )
            self.COPILOT_MEMORY_ENABLED = False
        return self

    def has_safe_memory_salt(self) -> bool:
        environments = {
            value.strip().lower() for value in (self.ENVIRONMENT, self.APP_ENV) if value
        }
        return not (
            environments.intersection({"production", "prod", "staging"})
            and self.COPILOT_SECRET_SALT.strip() == DEFAULT_COPILOT_SECRET_SALT
        )

    def has_sqlite_memory_enabled(self) -> bool:
        backend = (self.COPILOT_MEMORY_BACKEND or "auto").strip().lower()
        return bool(
            self.COPILOT_MEMORY_ENABLED
            and backend in {"auto", "sqlite"}
            and (self.COPILOT_MEMORY_SQLITE_PATH or "").strip()
        )

    def get_effective_gemini_key(self) -> Optional[str]:
        """Return the copilot Gemini key, isolated strictly to copilot and dev studio keys."""
        key = self.OPENUI_COPILOT_GEMINI_API_KEY or os.getenv("GOOGLE_STUDIO_API_KEY")
        if key and key.strip():
            return key.strip()
        return None


@lru_cache(maxsize=1)
def get_copilot_settings() -> CopilotSettings:
    """Cached singleton for copilot settings."""
    return CopilotSettings()


def get_copilot_health_status() -> Dict[str, Any]:
    """Report copilot status (ok / degraded / disabled) WITHOUT calling the model."""
    settings = get_copilot_settings()

    if not settings.COPILOT_ENABLED:
        return {
            "status": "disabled",
            "model": settings.COPILOT_MODEL,
            "memory_enabled": False,
            "reason": "COPILOT_ENABLED is false",
        }

    if settings.COPILOT_KILL_SWITCH:
        return {
            "status": "degraded",
            "model": settings.COPILOT_MODEL,
            "memory_enabled": settings.COPILOT_MEMORY_ENABLED,
            "reason": "Emergency kill switch active",
        }

    key = settings.get_effective_gemini_key()
    local_llm_url = (settings.COPILOT_LOCAL_LLM_URL or "").strip()
    active_model = (
        settings.COPILOT_LOCAL_LLM_MODEL
        if (local_llm_url and not key)
        else settings.COPILOT_MODEL
    )

    if not key and not local_llm_url:
        return {
            "status": "degraded",
            "model": settings.COPILOT_MODEL,
            "memory_enabled": settings.COPILOT_MEMORY_ENABLED,
            "reason": "OPENUI_COPILOT_GEMINI_API_KEY is not configured",
        }

    if not settings.has_safe_memory_salt():
        return {
            "status": "degraded",
            "model": active_model,
            "memory_enabled": False,
            "reason": "Memory requires a non-default COPILOT_SECRET_SALT in production/staging",
        }

    sqlite_memory_active = settings.has_sqlite_memory_enabled()
    if settings.COPILOT_MEMORY_ENABLED and not sqlite_memory_active and not settings.THESYS_API_KEY:
        return {
            "status": "degraded",
            "model": active_model,
            "memory_enabled": False,
            "reason": "Memory enabled but THESYS_API_KEY is not configured",
        }

    payload: Dict[str, Any] = {
        "status": "ok",
        "model": active_model,
        "embed_model": settings.COPILOT_EMBED_MODEL,
        "memory_enabled": settings.COPILOT_MEMORY_ENABLED,
        "local_llm_enabled": bool(local_llm_url),
        "reranker_min_score": settings.COPILOT_RERANKER_MIN_SCORE,
    }
    if settings.COPILOT_MEMORY_ENABLED:
        payload["memory_backend"] = "sqlite" if sqlite_memory_active else "mem0"
        if sqlite_memory_active:
            payload["memory_sqlite_path"] = settings.COPILOT_MEMORY_SQLITE_PATH
    if local_llm_url:
        payload["local_llm_model"] = settings.COPILOT_LOCAL_LLM_MODEL
    return payload
