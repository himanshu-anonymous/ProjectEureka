"""Configuration management for Project EUREKA using Pydantic Settings."""

from functools import lru_cache
from typing import Optional
from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Production settings for Project EUREKA (DGIPR Maha-Command Center)."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # Environment
    ENVIRONMENT: str = Field(default="development", description="Runtime environment")
    APP_ENV: str = Field(default="", description="Optional runtime environment alias")
    DEBUG: bool = Field(default=False, description="Debug mode")
    PROJECT_NAME: str = Field(default="Project EUREKA", description="DGIPR Command Center Engine")

    # Database URL override (e.g. SQLite for local testing or custom Postgres DSN)
    DATABASE_URL: Optional[str] = Field(default=None, description="Database URL override")

    # Explicit development-only fallback flag (STRICTLY FORBIDDEN IN PRODUCTION/STAGING)
    ALLOW_SQLITE_FALLBACK: bool = Field(
        default=False,
        description="Allow fallback to local SQLite when PostgreSQL is unreachable. Strictly forbidden in production and staging.",
    )

    @model_validator(mode="after")
    def validate_fallback_safety(self) -> "Settings":
        env_lower = (self.ENVIRONMENT or "").strip().lower()
        app_env_lower = (self.APP_ENV or "").strip().lower()
        is_prod_or_staging = env_lower in ("production", "prod", "staging") or app_env_lower in (
            "production",
            "prod",
            "staging",
        )
        allowed_sqlite_envs = ("development", "dev", "test", "demo", "local")

        if self.DATABASE_URL:
            db_url_clean = self.DATABASE_URL.strip()
            db_url_lower = db_url_clean.lower()
            if is_prod_or_staging and db_url_lower.startswith("sqlite"):
                raise ValueError(
                    f"SQLite DATABASE_URL '{db_url_clean}' is strictly prohibited in '{self.ENVIRONMENT}' environment. "
                    "Production and staging configurations must use PostgreSQL."
                )
            if db_url_lower.startswith("sqlite") and env_lower not in allowed_sqlite_envs:
                raise ValueError(
                    f"SQLite DATABASE_URL '{db_url_clean}' is not permitted in '{self.ENVIRONMENT}' environment. "
                    "SQLite is only permitted in development, dev, test, demo, or local environments."
                )
            supported_prefixes = ("postgresql://", "postgresql+", "sqlite://", "sqlite+")
            if not any(db_url_lower.startswith(p) for p in supported_prefixes):
                raise ValueError(
                    f"Unsupported database scheme in DATABASE_URL: '{db_url_clean}'. "
                    "Must be PostgreSQL or SQLite."
                )

        if is_prod_or_staging and self.ALLOW_SQLITE_FALLBACK:
            raise ValueError(
                f"ALLOW_SQLITE_FALLBACK is strictly prohibited in '{self.ENVIRONMENT}' environment. "
                "Production and staging configurations must fail fast if PostgreSQL is unavailable."
            )

        if is_prod_or_staging:
            secret = self.JWT_SECRET_KEY.strip()
            if (
                len(secret) < 32
                or len(set(secret)) < 12
                or secret == "dgipr_maha_command_center_secret_2026_key"
            ):
                raise ValueError(
                    "JWT_SECRET_KEY must be a non-default secret of at least 32 characters in production or staging."
                )
            self.JWT_SECRET_KEY = secret
        elif not self.JWT_SECRET_KEY:
            self.JWT_SECRET_KEY = "development-only-eureka-jwt-secret-not-for-production"
        return self

    # PostgreSQL 16
    POSTGRES_HOST: str = Field(default="localhost")
    POSTGRES_PORT: int = Field(default=5432)
    POSTGRES_DB: str = Field(default="eureka_master")
    POSTGRES_USER: str = Field(default="eureka_user")
    POSTGRES_PASSWORD: str = Field(default="eureka_secure_2026")
    POSTGRES_POOL_SIZE: int = Field(default=20)
    POSTGRES_MAX_OVERFLOW: int = Field(default=10)
    POSTGRES_POOL_TIMEOUT: int = Field(default=30)

    # Neo4j 5.x
    NEO4J_URI: str = Field(default="bolt://localhost:7687")
    NEO4J_USER: str = Field(default="neo4j")
    NEO4J_PASSWORD: str = Field(default="eureka_graph_2026")
    NEO4J_MAX_CONNECTION_LIFETIME: int = Field(default=3600)
    NEO4J_MAX_CONNECTION_POOL_SIZE: int = Field(default=50)

    # Redis & Celery
    REDIS_URL: str = Field(default="redis://localhost:6379/0")
    CELERY_BROKER_URL: str = Field(default="redis://localhost:6379/0")
    CELERY_RESULT_BACKEND: str = Field(default="redis://localhost:6379/1")
    CELERY_TASK_ALWAYS_EAGER: bool = Field(default=False)

    # Security & RBAC (JWT)
    JWT_SECRET_KEY: str = Field(default="")
    JWT_ALGORITHM: str = Field(default="HS256")
    ACCESS_TOKEN_EXPIRE_MINUTES: int = Field(default=480)  # 8 hours
    ALLOW_DEV_TOKEN_MINT: bool = Field(
        default=False,
        description="Explicit opt-in for local/test-only unauthenticated token minting (default false; rejected in production/staging).",
    )
    ENABLE_DEV_TOKEN_ENDPOINT: bool = Field(
        default=False,
        description="Deprecated alias for ALLOW_DEV_TOKEN_MINT.",
    )
    CORS_ALLOWED_ORIGINS: str = Field(
        default="", description="Comma-separated trusted browser origins for production Newspaper deployments.",
    )

    # WebAuthn (Face Lock / Biometrics - Zero biometric server storage)
    WEBAUTHN_RP_ID: str = Field(default="localhost", description="WebAuthn Relying Party ID")
    WEBAUTHN_RP_NAME: str = Field(default="DGIPR Command Center", description="WebAuthn RP Name")
    WEBAUTHN_ORIGIN: str = Field(default="http://localhost:3000", description="WebAuthn Origin")

    # Speech-to-Text Audio Transcription (Gemini API)
    GEMINI_API_KEY: Optional[str] = Field(default=None, description="Main Gemini API key for audio transcription")
    GEMINI_TRANSCRIBE_MODEL: str = Field(default="gemini-2.0-flash", description="Gemini transcription model")

    # Outbox Processor
    OUTBOX_POLL_INTERVAL_SECONDS: int = Field(default=5)
    OUTBOX_BATCH_SIZE: int = Field(default=100)
    OUTBOX_MAX_RETRIES: int = Field(default=5)
    OUTBOX_OUTAGE_MAX_BACKOFF_SECONDS: int = Field(default=60, ge=1)

    # Raw events whose binding task was lost
    RAW_EVENT_SWEEP_INTERVAL_SECONDS: int = Field(default=600, ge=60)
    RAW_EVENT_SWEEP_BATCH_SIZE: int = Field(default=100, ge=1, le=1000)
    RAW_EVENT_SWEEP_MIN_AGE_MINUTES: int = Field(default=10, ge=1)
    RAW_EVENT_SWEEP_MAX_AGE_HOURS: int = Field(default=168, ge=1)

    # Verified evidence index refresh
    EVIDENCE_INDEX_INTERVAL_SECONDS: int = Field(default=900, ge=60)
    EVIDENCE_INDEX_MAX_PAGES: int = Field(default=5, ge=1)

    # ML, NLP & Triton Inference
    MURIL_MODEL_ID: str = Field(default="google/muril-base-cased")
    MURIL_ONNX_ENABLED: bool = Field(
        default=False,
        description="Use self-hosted INT8 ONNX MuRIL engine instead of lexicon heuristics.",
    )
    MURIL_MODEL_DIR: str = Field(
        default="/models/muril",
        description="Directory containing quantized MuRIL model.onnx and tokenizer.json.",
    )
    STGNN_MODEL_DIR: str = Field(
        default="/models/stgnn",
        description="Directory containing exported stgnn_model.onnx and manifest.json.",
    )
    ONNX_INTRA_OP_THREADS: int = Field(
        default=4,
        description="CPU intra-op threads per ONNX Runtime session.",
    )
    WHISPER_MODEL_DIR: str = Field(
        default="/models/whisper",
        description="Directory containing faster-whisper CTranslate2 model artifacts.",
    )
    WHISPER_MODEL_SIZE: str = Field(
        default="small",
        description="Default faster-whisper model size identifier.",
    )
    WHISPER_COMPUTE_TYPE: str = Field(
        default="int8",
        description="CTranslate2 compute precision for self-hosted Whisper CPU inference.",
    )
    RSS_FEEDS_JSON: Optional[str] = Field(
        default=None,
        description="Optional JSON array or comma-separated RSS feed configurations.",
    )
    RSS_POLL_INTERVAL_SECONDS: int = Field(
        default=600,
        description="Interval in seconds for scheduled RSS feed polling.",
    )
    MAHASAMVAD_POLL_INTERVAL_SECONDS: int = Field(
        default=0,
        ge=0,
        description="Seconds between imports of new official releases (86400 is daily). 0 turns the import off.",
    )
    DEMO_ACCOUNTS: str = "dev.mankshu"  # comma-separated usernames whose rumour reports are samples
    FACT_CHECK_POLL_INTERVAL_SECONDS: int = Field(
        default=0,
        ge=0,
        description="Seconds between reads of the public fact-check feeds (900 is every 15 minutes). 0 turns them off.",
    )
    ML_CONFIDENCE_THRESHOLD: float = Field(
        default=0.55,
        description="Confidence threshold below which ML sentiment predictions abstain for human review.",
    )
    ALERT_NEGATIVE_RATIO_THRESHOLD: float = Field(
        default=0.60,
        description="Rolling negative event ratio threshold for district sentiment spike alerts.",
    )
    ALERT_MIN_STORIES: int = Field(default=5, ge=1, description="Fewest stories in the window before a negative share can raise an alert.")
    ALERT_STORE_ENABLED: bool = Field(default=False, description="Keep alerts for the Notifications page.")
    ALERT_EMAIL_ENABLED: bool = Field(default=False, description="Email new alerts. Needs the SMTP settings and an approved recipient list.")
    ALERT_EMAIL_RECIPIENTS_JSON: str = Field(
        default="[]", description='Approved recipients, e.g. [{"email": "a@example.com", "districts": ["MH-07"]}]. Leave districts out for the whole state.',
    )
    SMTP_HOST: str = ""
    SMTP_PORT: int = 587
    SMTP_USERNAME: str = ""
    SMTP_PASSWORD: str = ""
    SMTP_FROM: str = ""
    DEPARTMENT_TAGS_ENABLED: bool = Field(default=False, description="Tag new stories with departments and schemes.")
    DEPARTMENT_BRIEFS_ENABLED: bool = Field(default=False, description="Draft department briefs every morning.")
    ALERT_LOOKBACK_HOURS: int = Field(
        default=24,
        description="Rolling window in hours for custom governance alert evaluation.",
    )
    ALERT_SLA_WARNING_MINUTES: int = Field(
        default=70,
        description="Open rumor age in minutes before flagging 90-minute SLA breach risk.",
    )
    SEMIF_OPENJEV_ENDPOINT: Optional[str] = Field(default=None)
    TRITON_SERVER_URL: str = Field(default="localhost:8001", description="Triton inference server gRPC endpoint")
    TRITON_ENABLED: bool = Field(default=True, description="Enable Triton gRPC inference offload")

    # Newspaper Ingestion & OCR Subsystem (Phase 2 — disabled by default)
    NEWSPAPER_PIPELINE_ENABLED: bool = Field(
        default=False,
        description="Feature flag gating the isolated Newspaper ingestion, OCR, and storage subsystem.",
    )
    NEWSPAPER_STORAGE_ROOT: str = Field(
        default="./var/newspaper_assets",
        description="Private filesystem root for newspaper originals and rendered page assets (never publicly served).",
    )
    NEWSPAPER_OCR_LEASE_SECONDS: int = Field(
        default=300,
        description="Default worker lease duration in seconds for claiming a newspaper page.",
    )
    NEWSPAPER_OCR_MAX_ATTEMPTS: int = Field(
        default=3,
        description="Maximum OCR processing attempts per newspaper page before terminal failure.",
    )
    NEWSPAPER_OUTBOX_POLL_INTERVAL_SECONDS: int = Field(
        default=5,
        description="Celery Beat poll interval in seconds for newspaper_job_outbox and lease recovery.",
    )
    NEWSPAPER_CONTROL_QUEUE_ENABLED: bool = Field(
        default=False,
        description="Route newspaper dispatch, recovery and SFTP to a dedicated CPU control queue.",
    )
    NEWSPAPER_OUTBOX_BATCH_SIZE: int = Field(
        default=20,
        description="Maximum pending newspaper_job_outbox rows claimed per dispatcher tick.",
    )
    NEWSPAPER_OUTBOX_MAX_IN_FLIGHT: int = Field(
        default=0,
        description="Maximum published newspaper jobs globally; zero keeps legacy dispatch behavior.",
    )
    NEWSPAPER_ADAPTIVE_RESOURCES_ENABLED: bool = Field(
        default=False,
        description="Use hardware-aware startup settings and live resource admission guards.",
    )
    NEWSPAPER_ADAPTIVE_MAX_TILE_BATCH: int = Field(default=2, ge=1, le=8)
    NEWSPAPER_ADAPTIVE_MAX_RECOGNITION_BATCH: int = Field(default=4, ge=0, le=32)
    NEWSPAPER_ADAPTIVE_GPU_MAX_TEMP_C: int = Field(default=82, ge=65, le=90)
    NEWSPAPER_ADAPTIVE_RECHECK_SECONDS: int = Field(default=30, ge=5, le=300)
    NEWSPAPER_RECONSTRUCTION_DRAIN_ONLY: bool = Field(default=False)
    NEWSPAPER_RENDER_PREFETCH_PAGES: int = Field(
        default=0,
        description="Bounded number of prepared or preparing pages ahead of GPU inference; zero disables prefetch.",
    )
    NEWSPAPER_RENDER_CONCURRENCY: int = Field(
        default=1,
        description="Independent CPU rendering processes; benchmark before increasing.",
    )
    NEWSPAPER_RECONSTRUCTION_BACKLOG: int = Field(
        default=0,
        description="Maximum pending CPU reconstruction results; zero keeps inline reconstruction.",
    )
    NEWSPAPER_RECONSTRUCTION_CONCURRENCY: int = Field(
        default=1,
        description="Independent CPU reconstruction processes.",
    )
    NEWSPAPER_PADDLE_RECOGNITION_BATCH_SIZE: int = Field(
        default=0,
        description="Paddle text-recognition batch size; zero retains the installed pipeline default.",
    )
    NEWSPAPER_PADDLE_TILE_BATCH_SIZE: int = Field(
        default=1,
        description="Maximum tiles passed to one PaddleOCR prediction call; increase only after GPU memory testing.",
    )
    NEWSPAPER_OCR_RETRY_BASE_SECONDS: int = Field(
        default=15,
        description="Base delay in seconds before retrying a transiently failed newspaper page.",
    )
    NEWSPAPER_OUTBOX_STALE_DISPATCH_SECONDS: int = Field(
        default=120,
        description="Seconds after which an unstarted DISPATCHED outbox row is eligible for stale-dispatch recovery.",
    )
    NEWSPAPER_OCR_ENGINE: str = Field(
        default="mock",
        description="Configured OCR engine identifier for the isolated newspaper worker ('mock' by default; 'paddleocr_gpu' provisional GPU adapter; 'document_ai' requires explicit external opt-in).",
    )
    NEWSPAPER_WORKER_ROLE: Optional[str] = Field(
        default=None,
        description="Optional explicit worker role ('non_gpu', 'gpu', or 'control'); control workers handle acquisition and dispatch only.",
    )
    NEWSPAPER_PDF_TEXT_EXTRACTION_ENABLED: bool = Field(
        default=True,
        description="Evaluate native PDF text layer conservatively before invoking OCR engine.",
    )
    NEWSPAPER_PDF_RENDER_ENABLED: bool = Field(
        default=True,
        description="Render PDF-origin newspaper pages to private PNG assets independently of OCR.",
    )
    NEWSPAPER_REQUIRE_RENDERED_IMAGE: bool = Field(
        default=False,
        description="Require a hash-verified page image before any text extraction can complete.",
    )
    NEWSPAPER_RENDER_DPI: int = Field(
        default=300,
        description="Target DPI for permissive pypdfium2 PDF page rendering.",
    )
    NEWSPAPER_RENDER_MAX_DIMENSION_PX: int = Field(
        default=12000,
        description="Maximum rendered image width or height in pixels before bounded downscaling.",
    )
    NEWSPAPER_RENDER_MAX_PIXELS: int = Field(
        default=100_000_000,
        description="Maximum total rendered image pixels per page to bound worker memory usage.",
    )
    NEWSPAPER_PADDLE_DEVICE: str = Field(
        default="gpu:0",
        description="Mandatory GPU device target for provisional PaddleOCR GPU adapter (no silent CPU fallback).",
    )
    NEWSPAPER_PADDLE_LANG: str = Field(
        default="mr",
        description="Explicit language configuration passed to PaddleOCR (shares devanagari_PP-OCRv5_mobile_rec across Devanagari).",
    )
    NEWSPAPER_PADDLE_DET_MODEL: str = Field(
        default="PP-OCRv5_mobile_det",
        description="Tested PaddleOCR detection model name for provisional GPU extraction.",
    )
    NEWSPAPER_PADDLE_REC_MODEL: str = Field(
        default="devanagari_PP-OCRv5_mobile_rec",
        description="Tested PaddleOCR Devanagari recognition model name for provisional GPU extraction.",
    )
    NEWSPAPER_PADDLE_MAX_CANDIDATES: int = Field(
        default=10000,
        description="Minimum verified DBPostProcess.max_candidates limit avoiding dense broadsheet contour truncation.",
    )
    NEWSPAPER_PADDLE_TILING_ENABLED: bool = Field(
        default=True,
        description="Enable bounded overlapping tiling when rendered page dimensions exceed tile trigger threshold.",
    )
    NEWSPAPER_PADDLE_TILE_TRIGGER_MAX_SIDE_PX: int = Field(
        default=4000,
        description="Max page side threshold above which overlapping tiling activates (matches DetResizeForTest limit).",
    )
    NEWSPAPER_PADDLE_TILE_MAX_WIDTH_PX: int = Field(
        default=3520,
        description="Configurable maximum tile width in pixels for overlapping broadsheet tiling.",
    )
    NEWSPAPER_PADDLE_TILE_MAX_HEIGHT_PX: int = Field(
        default=3520,
        description="Configurable maximum tile height in pixels for overlapping broadsheet tiling.",
    )
    NEWSPAPER_PADDLE_TILE_OVERLAP_PX: int = Field(
        default=400,
        description="Configurable overlap in pixels between adjacent tiles.",
    )
    NEWSPAPER_PADDLE_MAX_TILES_PER_PAGE: int = Field(
        default=16,
        description="Hard upper bound on tiles generated for a single page.",
    )
    NEWSPAPER_OCR_SAVE_EVIDENCE: bool = Field(
        default=True,
        description="Persist private per-page OCR raw region/layout evidence JSON for diagnostics (never public).",
    )
    NEWSPAPER_SEARCH_DEFAULT_ARCHIVE_DAYS: int = Field(
        default=7,
        description="Default IST calendar-day window for archive-wide Newspaper search when no edition or date filter is given.",
    )
    NEWSPAPER_SEARCH_MAX_ARCHIVE_DAYS: int = Field(
        default=30,
        description="Maximum single-request IST calendar-day span for archive-wide Newspaper search.",
    )
    NEWSPAPER_SEARCH_TIMEOUT_MS: int = Field(
        default=5000,
        description="Transaction-local PostgreSQL statement_timeout in milliseconds for Newspaper search queries.",
    )
    NEWSPAPER_OCR_EXTERNAL_ENABLED: bool = Field(
        default=False,
        description="Explicit opt-in gate required before any newspaper worker may send content to an external cloud OCR provider.",
    )
    NEWSPAPER_SFTP_ENABLED: bool = Field(
        default=False,
        description="Explicit opt-in gate for outbound pull-only SFTP newspaper acquisition (automatic polling disabled by default).",
    )
    NEWSPAPER_SFTP_POLL_INTERVAL_SECONDS: int = Field(
        default=60,
        ge=15,
        description="Seconds between scheduled pull-only SFTP acquisition checks.",
    )
    NEWSPAPER_SFTP_HOST: Optional[str] = Field(
        default=None,
        description="Target SFTP server hostname for authorized outbound pull-only acquisition.",
    )
    NEWSPAPER_SFTP_PORT: int = Field(
        default=22,
        description="Target SFTP server port.",
    )
    NEWSPAPER_SFTP_USERNAME: Optional[str] = Field(
        default=None,
        description="Username for outbound SFTP pull acquisition.",
    )
    NEWSPAPER_SFTP_KNOWN_HOSTS_PATH: Optional[str] = Field(
        default=None,
        description="Path to OpenSSH known_hosts file used for strict SFTP host-key verification.",
    )
    NEWSPAPER_SFTP_HOST_KEY_FINGERPRINT: Optional[str] = Field(
        default=None,
        description="Optional pinned SHA-256 host-key fingerprint (e.g. 'SHA256:...') for SFTP host verification.",
    )
    NEWSPAPER_SFTP_PRIVATE_KEY_PATH: Optional[str] = Field(
        default=None,
        description="Path to private SSH key file for outbound SFTP pull authentication.",
    )
    NEWSPAPER_SFTP_REMOTE_DIR: str = Field(
        default="/outbound",
        description="Read-only remote directory polled by outbound SFTP acquisition adapter.",
    )
    NEWSPAPER_SFTP_CONNECT_TIMEOUT_SECONDS: float = Field(
        default=10.0,
        description="Bounded TCP/SSH connection timeout in seconds for SFTP pull.",
    )
    NEWSPAPER_SFTP_OPERATION_TIMEOUT_SECONDS: float = Field(
        default=30.0,
        description="Bounded SFTP channel/read timeout in seconds.",
    )
    NEWSPAPER_SFTP_MIN_FILE_STABILITY_SECONDS: float = Field(
        default=5.0,
        description="Minimum age/quiet window in seconds before pulling a remote SFTP file.",
    )
    NEWSPAPER_SFTP_MAX_FILES_PER_POLL: int = Field(
        default=10,
        description="Maximum remote candidate files inspected per bounded SFTP poll invocation.",
    )
    GCP_PROJECT_ID: Optional[str] = Field(
        default=None,
        description="Google Cloud project ID for Document AI Enterprise OCR (opt-in only; uses ADC credentials).",
    )
    DOCUMENT_AI_LOCATION: str = Field(
        default="asia-south1",
        description="Document AI processing region (e.g., asia-south1 for India residency, us, eu).",
    )
    DOCUMENT_AI_PROCESSOR_ID: Optional[str] = Field(
        default=None,
        description="Document AI Enterprise Document OCR processor ID.",
    )
    DOCUMENT_AI_PROCESSOR_VERSION: Optional[str] = Field(
        default=None,
        description="Explicit Document AI processor version ID (e.g., pretrained-ocr-v2.1-2024-08-07).",
    )
    DOCUMENT_AI_TIMEOUT_SECONDS: float = Field(
        default=60.0,
        description="RPC timeout in seconds for Document AI online processing requests.",
    )

    @property
    def newspaper_is_configured_safely(self) -> bool:
        """Check whether Newspaper storage and lease settings are valid without breaking core app startup."""
        storage_root = (self.NEWSPAPER_STORAGE_ROOT or "").strip()
        return bool(
            storage_root
            and self.NEWSPAPER_OCR_LEASE_SECONDS >= 30
            and self.NEWSPAPER_OCR_MAX_ATTEMPTS >= 1
            and self.NEWSPAPER_OUTBOX_POLL_INTERVAL_SECONDS >= 1
            and self.NEWSPAPER_OUTBOX_BATCH_SIZE >= 1
            and self.NEWSPAPER_OUTBOX_MAX_IN_FLIGHT >= 0
            and 0 <= self.NEWSPAPER_RENDER_PREFETCH_PAGES <= 16
            and 1 <= self.NEWSPAPER_RENDER_CONCURRENCY <= 4
            and 0 <= self.NEWSPAPER_RECONSTRUCTION_BACKLOG <= 16
            and 1 <= self.NEWSPAPER_RECONSTRUCTION_CONCURRENCY <= 4
            and 0 <= self.NEWSPAPER_PADDLE_RECOGNITION_BATCH_SIZE <= 32
            and 1 <= self.NEWSPAPER_PADDLE_TILE_BATCH_SIZE <= 8
            and (not self.NEWSPAPER_RENDER_PREFETCH_PAGES or self.NEWSPAPER_PDF_RENDER_ENABLED)
            and self.NEWSPAPER_OCR_RETRY_BASE_SECONDS >= 0
            and self.NEWSPAPER_OUTBOX_STALE_DISPATCH_SECONDS >= 1
            and self.NEWSPAPER_RENDER_DPI >= 72
            and self.NEWSPAPER_RENDER_MAX_DIMENSION_PX >= 256
            and self.NEWSPAPER_RENDER_MAX_PIXELS >= 65536
            and self.NEWSPAPER_PADDLE_MAX_CANDIDATES >= 100
            and self.NEWSPAPER_PADDLE_TILE_OVERLAP_PX >= 0
            and self.NEWSPAPER_PADDLE_MAX_TILES_PER_PAGE >= 1
            and 1 <= self.NEWSPAPER_SFTP_PORT <= 65535
            and self.NEWSPAPER_SFTP_MAX_FILES_PER_POLL >= 1
        )

    @property
    def async_database_url(self) -> str:
        """Construct PostgreSQL async connection URL for asyncpg or SQLite fallback."""
        if self.DATABASE_URL:
            db_url = self.DATABASE_URL.strip()
            if db_url.startswith("sqlite"):
                if "+aiosqlite" in db_url:
                    return db_url
                return db_url.replace("sqlite://", "sqlite+aiosqlite://", 1)
            if db_url.startswith("postgresql://") and "+asyncpg" not in db_url:
                return db_url.replace("postgresql://", "postgresql+asyncpg://", 1)
            elif "+psycopg2" in db_url:
                return db_url.replace("+psycopg2", "+asyncpg", 1)
            return db_url
        return (
            f"postgresql+asyncpg://{self.POSTGRES_USER}:{self.POSTGRES_PASSWORD}@"
            f"{self.POSTGRES_HOST}:{self.POSTGRES_PORT}/{self.POSTGRES_DB}"
        )

    @property
    def sync_database_url(self) -> str:
        """Construct PostgreSQL sync connection URL for psycopg2/alembic or SQLite fallback."""
        if self.DATABASE_URL:
            db_url = self.DATABASE_URL.strip()
            if db_url.startswith("sqlite"):
                if "+aiosqlite" in db_url:
                    return db_url.replace("+aiosqlite", "", 1)
                return db_url
            if db_url.startswith("postgresql://") and "+psycopg2" not in db_url:
                return db_url.replace("postgresql://", "postgresql+psycopg2://", 1)
            elif "+asyncpg" in db_url:
                return db_url.replace("+asyncpg", "+psycopg2", 1)
            return db_url
        return (
            f"postgresql+psycopg2://{self.POSTGRES_USER}:{self.POSTGRES_PASSWORD}@"
            f"{self.POSTGRES_HOST}:{self.POSTGRES_PORT}/{self.POSTGRES_DB}"
        )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Singleton getter for application settings."""
    return Settings()
