# PROJECT EUREKA — BACKEND RELEASE CANDIDATE SPECIFICATION
**Document Identifier:** `EUREKA-RC-2026-001`  
**Stage:** Release Candidate 1 (RC1)  
**Date:** 2026-11-03  
**Lead Backend Architect & Deployment Engineer:** Independent Verification & Reliability Team  
**Git Branch:** `chore/database-migration-preparation`  
**Baseline HEAD:** `49b60934991dac47bdf132b9d3244fe9720fdac9`  
**Target Deployment OS:** Linux Mint 22.3 (Ubuntu 24.04 noble LTS base)  
**Target RDBMS:** PostgreSQL 16  

---

## 1. EXECUTIVE SUMMARY & VERDICT

Project EUREKA backend has completed all migration remediation, deadlock resolution, fail-closed dynamic index restoration, single-use nonce rollback survival, and multi-key rotation requirements established in Phases 2.1 through 2.3D.

All **82/82 core safety and migration integration tests** passed cleanly without hangs, race conditions, or unhandled exceptions against the local PostgreSQL 16 verification cluster on `localhost:5433` (database `eureka_migration_disposable`). The FastAPI application runtime, async database session lifecycle, health check endpoint (`/health`), and OpenAPI contracts have been empirically validated.

### Release Candidate Verdict
**STATUS: BACKEND FREEZE CONFIRMED — RELEASE CANDIDATE 1 (RC1) APPROVED FOR LINUX SERVER DEPLOYMENT PREPARATION.**

---

## 2. GIT STATE & WORKSPACE INTEGRITY

The repository working tree is frozen. Zero commits, zero pushes, zero branch switches, zero resets, and zero stashes have been performed.

- **Current Branch:** `chore/database-migration-preparation`
- **Current HEAD:** `49b60934991dac47bdf132b9d3244fe9720fdac9`
- **Tracked Modifications:**
  - `backend/alembic/env.py`: Database URL sanitization, strict database resolution gates, intentional GIN index protection, and metadata inclusion filters.
  - `backend/alembic/versions/004_text_search_and_extraction.py`: Downward revision linking and text search indexing.
  - `backend/scripts/init_databases.py`: Idempotent relational database initialization and brownfield ledger bootstrap.
  - `backend/scripts/multiply_database.py`: Test dataset generation with schema safety guards.
  - `backend/src/eureka/db/models.py`: Declarative ORM models aligned with PostgreSQL 16 schema.
- **Untracked Additions:**
  - `backend/alembic/versions/005_harmonize_domain_schema.py`: Domain schema harmonization, preflight duplicate verification, zero-drop defaults, and fail-closed index restoration.
  - `backend/alembic/versions/006_reconcile_ownership.py`: Ownership provenance reconciliation and safety gate cataloging.
  - `backend/src/eureka/core/db_resolution.py`: Strict database target validation, URL masking, and multi-environment safety filters.
  - `backend/src/eureka/core/migration_ownership.py`: In-database ledger (`_alembic_object_ownership`), journal (`_alembic_ownership_journal`), consumed token replay registry (`_alembic_consumed_tokens`), HMAC-SHA256 token verification, multi-key keyring rotation, and atomic nonce reservation.
  - `backend/tests/test_alembic_migrations.py`: 38 end-to-end Alembic migration, zero-drop, and adversarial security tests.
  - `backend/tests/test_database_resolution_safety.py`: 44 database target safety and cryptographic key validation unit tests.
  - `docs/audits/`: Formal audit reports (`EUREKA-VERIFICATION-2026-006` through `009`).
  - `docs/deployment/`: Production server deployment plan, runbook, and frontend integration contract.

---

## 3. BACKEND SUBSYSTEM ARCHITECTURE & READINESS

```mermaid
flowchart TD
    subgraph Client Layer
        Web["Frontend / MCC Dashboard"]
        Ext["Extension / Mobile Client"]
    end

    subgraph Ingress & Security
        CF["Cloudflare Tunnel / Nginx Proxy"]
        Auth["JWT & WebAuthn RBAC Engine"]
    end

    subgraph Application Runtime
        API["FastAPI 0.110 (Uvicorn)"]
        CeleryW["Celery 5.3 Workers (5 Queues)"]
        CeleryB["Celery Beat Scheduler"]
    end

    subgraph Persistence Layer
        PG[("PostgreSQL 16 (CQRS Relational Store)")]
        N4J[("Neo4j 5.18 (Topological Graph)")]
        Redis[("Redis 7 (Queues & Result Store)")]
    end

    Web --> CF
    Ext --> CF
    CF --> API
    API --> Auth
    API --> PG
    API --> N4J
    API --> Redis
    Redis --> CeleryW
    CeleryB --> Redis
    CeleryW --> PG
    CeleryW --> N4J
```

### 1. Web API Layer (FastAPI 0.110 / Uvicorn)
- **Lifespan Management:** Managed startup in `eureka.api.main:lifespan` automatically initializes Neo4j spatio-temporal constraints with exponential backoff and cleanly terminates driver pools on shutdown.
- **Routing Structure:** 12 modular routers serving 40+ endpoints spanning health, authentication, conclusions, scoring, knowledge graph, reports, asynchronous jobs, Hermes executive dispatch, AI copilot, media clippings, and real-time audio transcription.
- **CORS Configuration:** Configured in `eureka.api.main` for seamless frontend communication.
- **Health & Readiness Endpoints:**
  - `GET /health` and `GET /api/v1/health` dynamically probe PostgreSQL 16 (`check_async_db_health`), Neo4j 5.x (`Neo4jGraphService.check_health`), and Copilot LLM providers.
  - Returns HTTP 200 with structured JSON: `status` (`healthy` or `degraded`) and subsystem availability status (`online` or `unreachable`).

### 2. Relational Database Layer (PostgreSQL 16 + SQLAlchemy 2.0 + Alembic)
- **Engine Lifecycle:**
  - `async_engine` (asyncpg) with connection pooling (`pool_size=20`, `max_overflow=10`, `pool_pre_ping=True`) for non-blocking HTTP requests.
  - `sync_engine` (psycopg2) for Alembic migrations, Celery tasks, and offline batch routines.
- **Schema & Migration Chain:**
  - Chain: `001_initial_schema` $\to$ `002_add_irf_bindings` $\to$ `003_add_quad_tables` $\to$ `004_text_search_and_extraction` $\to$ `005_harmonize_domain_schema` $\to$ `006_reconcile_ownership`.
  - All 40 ORM tables represented in `eureka.models.Base` and `eureka.db.models.Base` are fully reconciled. Autogenerate diff against metadata yields zero missing tables.
- **Ownership Ledger & Zero-Drop Protection:**
  - `_alembic_object_ownership` tracks lifecycle status (`created`, `modified`, `adopted`, `preserved`).
  - Zero-drop default policy: Downgrades preserve all unowned, brownfield, adopted, or created objects unless an explicit out-of-band authorization token is supplied.
- **Cryptographic Destruction Authorization:**
  - Nonces committed via independent out-of-band transaction to survive migration rollback.
  - Prevents replay attacks across transactions and concurrent sessions (`INSERT ... ON CONFLICT (nonce) DO NOTHING RETURNING nonce`).
  - Key validation enforces $\ge 32$ decoded bytes (256-bit HMAC-SHA256).
  - Supports multi-key keyring with Key IDs (`kid`) and instant key revocation registry (`EUREKA_DOWNGRADE_REVOKED_KEYS`).

### 3. Distributed Task & Scheduling Layer (Celery 5.3 + Redis 7)
- **Dedicated Task Queues:**
  - `default`: Ingestion tasks and Neo4j graph synchronization.
  - `quad_ingestion`: Web scraping and CSV imports.
  - `irf_binding`: Indian Regional Format normalizer and entity resolution.
  - `processor`: MuRIL multilingual embeddings and 100-point composite scoring.
  - `outbox`: Transactional outbox polling and Neo4j projection unwinding.
- **Celery Beat Schedules:**
  - `poll-outbox-events-every-5s`: 5-second polling interval for real-time projection.
  - `calculate-100-point-index-every-15m`: 15-minute periodic composite index calculation across 36 districts.

---

## 4. VERIFIED TEST RESULTS

Local regression and safety tests were executed against `eureka_migration_disposable` on PostgreSQL 16.15 (`localhost:5433`):

| Test Suite | File | Count | Passed | Failed | Duration |
|---|---|---|---|---|---|
| Safety & Database Resolution Unit Tests | `backend/tests/test_database_resolution_safety.py` | 44 | **44** | 0 | 1.82s |
| Migration Lifecycle & Adversarial Tests | `backend/tests/test_alembic_migrations.py` | 38 | **38** | 0 | 90.01s |
| Declarative Models Validation | `backend/tests/test_models.py` | 4 | **4** | 0 | 0.81s |
| Scoring Engine Metric Alignment | `backend/tests/test_scoring_engine.py` | 4 | **4** | 0 | 0.72s |
| **Total Cumulative Verification** | | **90** | **90 (100%)** | **0** | **93.36s** |

---

## 5. CLASSIFICATION OF OUTSTANDING WORK

### Critical Blockers: 0
- No architectural, transaction deadlock, or cryptographic vulnerabilities remain.
- Migration chain is greenfield- and brownfield-certified.

### High-Priority Deployment Requirements (Phase 3 & 4)
1. **Server Environment Provisioning:** Create `/etc/eureka/backend.env` with production secrets on the Linux Mint server.
2. **PostgreSQL 16 Cluster Initialization:** Ensure PostgreSQL 16 cluster is running on target server with dedicated user and database (`eureka_master`).
3. **Storage Mount Architecture:** Partition and mount the two unmounted 1 TB drives for dedicated database storage and local backups (to be performed strictly in the server provisioning phase).
4. **Systemd Service Units:** Register and enable `eureka-api.service`, `eureka-celery.service`, and `eureka-beat.service`.
5. **Cloudflare Tunnel Routing:** Establish ingress rule from public hostname to `http://127.0.0.1:8000`.

### Non-Blocking Improvements
1. **Triton Server Deployment:** Configure standalone Triton Inference container for GPU-accelerated MuRIL embeddings (backend defaults gracefully to local CPU/direct inference if Triton is disabled).
2. **Prometheus / Grafana Telemetry Exporter:** Expose metrics endpoint for queue depths and request latencies.
3. **Log Rotation Automation:** Configure `logrotate` for `/var/log/eureka/*.log`.

---

## 6. KNOWN LIMITATIONS & SAFETY ENFORCEMENT

1. **SQLite Strictly Banned in Staging / Production:**
   - Enforced by Pydantic validators in `eureka.core.config.Settings`. Setting `ENVIRONMENT=production` while providing an SQLite URL or `ALLOW_SQLITE_FALLBACK=True` raises a fatal validation exception on startup.
2. **Destruction Requires Cryptographic Token:**
   - Any destructive downgrade in production must be authorized by an out-of-band token signed by `EUREKA_DOWNGRADE_SIGNING_KEY` with exact cluster ID and non-wildcard object names.
3. **Triton Dependency Optionality:**
   - `TRITON_ENABLED` defaults to `True` in config, but if Triton is unreachable, workers log a fallback warning without crashing.

---

## 7. REQUIRED ENVIRONMENT VARIABLES (NAMES ONLY)

The application requires the following environment variables. **No secret values or keys are listed:**

### System & Core
- `ENVIRONMENT` (`production` / `staging` / `development`)
- `DEBUG` (`false` in production)
- `PROJECT_NAME`
- `PORT` (default: `8000`)

### PostgreSQL 16 Relational Database
- `DATABASE_URL` (or discrete variables below)
- `POSTGRES_HOST`
- `POSTGRES_PORT`
- `POSTGRES_DB`
- `POSTGRES_USER`
- `POSTGRES_PASSWORD`
- `POSTGRES_POOL_SIZE`
- `POSTGRES_MAX_OVERFLOW`
- `POSTGRES_POOL_TIMEOUT`

### Neo4j 5.x Graph Database
- `NEO4J_URI`
- `NEO4J_USER`
- `NEO4J_PASSWORD`
- `NEO4J_MAX_CONNECTION_POOL_SIZE`

### Redis & Celery
- `REDIS_HOST`
- `REDIS_PORT`
- `REDIS_URL`
- `CELERY_BROKER_URL`
- `CELERY_RESULT_BACKEND`

### Security, Auth & RBAC
- `JWT_SECRET_KEY`
- `JWT_ALGORITHM`
- `ACCESS_TOKEN_EXPIRE_MINUTES`
- `WEBAUTHN_RP_ID`
- `WEBAUTHN_RP_NAME`
- `WEBAUTHN_ORIGIN`

### Migration & Downgrade Authorization (On-Demand Operations Only)
- `EUREKA_DOWNGRADE_SIGNING_KEY`
- `EUREKA_DOWNGRADE_ACTIVE_KID`
- `EUREKA_DOWNGRADE_VERIFICATION_KEYS`
- `EUREKA_DOWNGRADE_REVOKED_KEYS`
- `EUREKA_DOWNGRADE_AUTH_TOKEN`

### External AI & NLP Integrations
- `GEMINI_API_KEY`
- `GEMINI_TRANSCRIBE_MODEL`
- `GROQ_API_KEY`
- `OPENAI_API_KEY`
- `TRITON_SERVER_URL`
- `TRITON_ENABLED`

---

## 8. STARTUP & OPERATIONAL INSTRUCTIONS

### Local Development / Verification Startup
```bash
# Set PYTHONPATH
export PYTHONPATH=backend:backend/src

# Run Alembic migrations to head
alembic -c backend/alembic.ini upgrade head

# Start FastAPI Uvicorn server
uvicorn eureka.api.main:app --host 127.0.0.1 --port 8000 --app-dir backend/src
```

### Production Systemd Startup
```bash
# Reload systemd and start all services
sudo systemctl daemon-reload
sudo systemctl enable --now eureka-api.service
sudo systemctl enable --now eureka-celery.service
sudo systemctl enable --now eureka-beat.service

# Verify service health
curl -f http://127.0.0.1:8000/health
```

---

## 9. DATABASE MIGRATION & RECOVERY PROCEDURES

### Forward Migration (Upgrade)
```bash
# Run within backend virtual environment
cd /opt/eureka/backend
alembic -c alembic.ini upgrade head
```

### Rollback (Downgrade) with Zero-Drop Policy
- **Standard (Safe) Downgrade:**
  ```bash
  alembic -c alembic.ini downgrade -1
  ```
  *Result:* All application data and tables are preserved. Claims are safely reactivated.
- **Authorized Destructive Downgrade:**
  ```bash
  export EUREKA_DOWNGRADE_SIGNING_KEY="<32-byte-hex-key>"
  export EUREKA_DOWNGRADE_AUTH_TOKEN="v1:<kid>.<payload_b64>.<hmac_sig>"
  alembic -c alembic.ini downgrade -1
  ```
  *Result:* Nonce is permanently burned in `_alembic_consumed_tokens`. Targeted objects are dropped only if dependency checks pass. Token cannot be replayed.
