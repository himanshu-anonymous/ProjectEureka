# PROJECT EUREKA: PRODUCTION READINESS AUDIT & POSTGRESQL MIGRATION SPECIFICATION

**Document Reference:** `EUREKA-AUDIT-2026-001`  
**Classification:** Enterprise Engineering / Restricted Internal  
**Author:** Principal Backend Architect, PostgreSQL Reliability Engineer & Security Reviewer  
**Audit Target:** Project EUREKA Monorepo (`main` branch)  
**Host Target:** Dedicated Linux Mint Server (6-core Xeon @ 2.5 GHz, 12 GB DDR3 RAM, 2.5 TB HDD)  
**Audit Date:** November 2, 2026  

---

## 1. Executive Summary

Project EUREKA represents an autonomous, real-time media intelligence and narrative governance engine architected for the Directorate General of Information and Public Relations (DGIPR), Government of Maharashtra. The platform operates on a dual-engine architecture: a high-throughput relational/CQRS store (PostgreSQL 16), an interconnected topological knowledge graph (Neo4j 5.x), an asynchronous task processing mesh (Celery + Redis 7), and an Edge Presentation Layer (Next.js 16 on Vercel).

This audit provides a technically evidenced, forensic evaluation of the backend and PostgreSQL deployment baseline to prepare the migration of the authoritative database from the development PC's Docker environment to a dedicated Linux Mint server.

### Key Audit Findings
1. **Docker Runtime State:** On the development PC, Docker Desktop Linux Engine is currently halted (`open //./pipe/dockerDesktopLinuxEngine: The system cannot find the file specified`). The local application environment currently defaults to SQLite fallback mode (`eureka_db.db`, 23,109,632 bytes).
2. **Database Identity Bifurcation:** The repository exhibits a naming and port split between legacy SAVI specifications (`savi_master`, user `savi_admin`, port 5433) and modernized EUREKA configurations (`eureka_master`, user `eureka_user`, port 5432). The active `.env` file binds to the port 5433 configuration.
3. **Critical Schema Drift in Alembic Migrations (P0):**
   - Alembic revisions (`001` through `004`) define only 26 tables.
   - Fourteen (14) core domain tables defined in `eureka.models.orm` (`divisions`, `districts`, `district_aliases`, `district_adjacencies`, `departments`, `information_offices`, `users`, `report_parameters`, `report_periods`, `report_submissions`, `report_entries`, `entry_social_metrics`, `scoring_config_versions`) and one high-throughput table (`media_events` from `eureka.db.models`) **do not exist in any Alembic migration**.
   - Running `alembic upgrade head` on a clean PostgreSQL instance unconditionally fails at revision `004` because it attempts to create GIN trigram indexes on `media_events`, which was never created by migrations `001`–`003`.
4. **Domain Correctness Verified:** The 3-pillar governance model (Volume 35%, Sentiment 35%, Crisis SLA 30% = 100 Points Total) is **100% verified** in `backend/src/eureka/scoring/scoring_engine.py`. Legacy Turnaround Time (TAT) is hardcoded to `0.0` and excluded from scoring logic.
5. **Target Hardware Compatibility:** The Linux Mint server's hardware (12 GB DDR3 RAM, 6-core Xeon, 2.5 TB rotational HDD) is well-suited for PostgreSQL 16, but requires strict disk I/O tuning (`random_page_cost = 4.0`, conservative `effective_io_concurrency = 2`) to avoid rotational thrashing.

---

## 2. Verified Repository Baseline

### 2.1 Git Repository State
All inspection commands were executed directly against the local repository without modification.

| Parameter | Verified Value | Execution Evidence / Command Output |
| :--- | :--- | :--- |
| **Current Branch** | `main` | `git status` -> `On branch main, up to date with 'origin/main'` |
| **Commit SHA (Full)** | `49b60934991dac47bdf132b9d3244fe9720fdac9` | `git rev-parse HEAD` |
| **Commit SHA (Short)** | `49b6093` | `git log -n 1 --oneline` |
| **Working Tree State**| Clean | `nothing to commit, working tree clean` |
| **Uncommitted Changes**| None (0 files modified) | `git status --porcelain` returns empty |

### 2.2 Branch Topology & Recent History
A comprehensive audit of local and remote branches reveals:
- Local branches: `copilot-v3`, `feat/nirdeshak-multi-graphs`, `feature/frontend-backend-integration`, `feature/meeting-changes`, `feature/nirdeshak-v2`, `feature/open-ui-copilot`, `main` (active), `test/backend-testing`.
- Remote branches: `origin/main`, `origin/feat/nirdeshak-multi-graphs`, `origin/feature/open-ui-copilot`, `origin/fix/ci-postgres-init`, `origin/frontend`, `origin/frontend-parth`, `origin/test/backend-testing`.
- Upstream alignment: `origin/test/backend-testing` and `origin/fix/ci-postgres-init` have 0 commits ahead of `main`. `main` contains all merged backend and frontend updates.

### 2.3 Recent Database & Backend Commits
```
49b6093 docs: synchronize ARCHITECTURE.md and context.md with Nirdeshak v2, OpenUI multi-graphs, and edge production hardening
f505d87 feat(integration): connect frontend-parth UI/UX with Nirdeshak v2 backend engine
3f451de feat(copilot): EUREKA Nirdeshak v2 Phase 2 text retrieval and graph context (Alembic 004)
7fc9c36 feat(copilot): phase 1 evidence-first verified answers with claims, verifier, and provenance
5864a61 fix(backend): validate production database url, fix health check fallback, and harmonize scoring docs
```

### 2.4 Safest Branching Point
The safest and most reliable point to branch audit and repair work is:  
**`main` at commit `49b60934991dac47bdf132b9d3244fe9720fdac9`**.

---

## 3. Documented Versus Verified Implementation Matrix

| Architecture Component | Documented Intent (`ARCHITECTURE.md` / `context.md`) | Verified Implementation in Codebase | Verification Status | Evidencing File & Line Number |
| :--- | :--- | :--- | :--- | :--- |
| **PostgreSQL Version** | PostgreSQL 16 Master ACID Store | `postgres:16-alpine` specified in Compose files; serverless SQLite used on Dev PC | **Partially Verified** (Configured, but container not running) | `docker/docker-compose.yml:3`, `backend/docker-compose.yml:3` |
| **Database Name & Port** | Port 5432, `eureka_master` | `.env` specifies Port 5433, `savi_master`, user `savi_admin` | **Divergent** (Config split between SAVI & EUREKA) | `.env:15-28`, `backend/docker-compose.yml:7-11` |
| **Alembic Migrations** | Full lifecycle schema management for all 39 tables | Migrations 001–004 cover only 26 tables; 14 core tables missing; `media_events` missing | **Defective / High Risk** (Migration 004 fails on clean DB) | `backend/alembic/versions/004_text_search_and_extraction.py:96-103` |
| **100-Point Scoring Model** | 35% Volume, 35% Sentiment, 30% Crisis SLA; 0% TAT | Volume (35), Sentiment (35), Crisis SLA (30), TAT hardcoded to 0.0 | **100% Verified** | `backend/src/eureka/scoring/scoring_engine.py:7-10, 52-97, 189-191` |
| **Zero Rumors SLA Rule** | 0 rumors = 30 pts; 1+ unrefuted rumors past 90m = 0 pts | `total_rumors == 0 -> 30.0 pts`; ratio computed with `< 90.0` min | **100% Verified** | `backend/src/eureka/scoring/scoring_engine.py:93-96` |
| **Transactional Outbox** | PostgreSQL outbox polled via `FOR UPDATE SKIP LOCKED` -> Neo4j | Implemented using `select(OutboxEvent).with_for_update(skip_locked=True)` | **100% Verified** | `backend/src/eureka/conclusion/outbox_worker.py:249-254` |
| **Dead-Letter Handling** | Retry count tracking and error logging on outbox failures | `retry_count += 1`; marks `status = FAILED` when retries $\ge 5$ | **100% Verified** | `backend/src/eureka/conclusion/outbox_worker.py:268-276` |
| **SQLite Fallback Safety** | Strictly forbidden in production; fails fast on connection errors | Pydantic validator rejects SQLite & fallback flag if `ENVIRONMENT=production` | **100% Verified** | `backend/src/eureka/core/config.py:33-64`, `test_database_safety.py:1-100` |
| **FTS & Trigram Search** | Postgres `pg_trgm` and `simple` dictionary text retrieval | SQL creates extension and GIN indexes across 5 tables (if table exists) | **Verified with Schema Caveat** | `backend/alembic/versions/004_text_search_and_extraction.py:31-140` |

---

## 4. PostgreSQL Deployment & Schema Audit

### 4.1 Deployment Topologies in Codebase
The repository contains three separate Docker Compose definitions with conflicting database specifications:

```
+----------------------------------------------------------------------------------------------------+
|                                    COMPOSE CONFIGURATION MATRIX                                    |
+--------------------------+-----------------------+----------------------+--------------------------+
| Parameter                | docker/docker-compose | backend/docker-compo | docker-compose.vps.yml   |
+--------------------------+-----------------------+----------------------+--------------------------+
| Container Name           | savi-postgres-master  | eureka_postgres      | savi-postgres-master     |
| Image                    | postgres:16-alpine    | postgres:16-alpine   | postgres:16-alpine       |
| Host Port Binding        | 5433:5432             | 5432:5432            | 5433:5432                |
| Target Database          | savi_master           | eureka_master        | savi_master              |
| Default User             | savi_admin            | eureka_user          | savi_user                |
| Volume Name              | postgres_data         | eureka_pgdata        | savi_pg_data             |
| Init SQL Script Mounted  | ./init_postgres.sql   | None                 | ./docker/init_postgres.s |
+--------------------------+-----------------------+----------------------+--------------------------+
```

### 4.2 Local Environment Inspection
- Command: `docker ps -a`
- Result: **Failed with error**:  
  `failed to connect to the docker API at npipe:////./pipe/dockerDesktopLinuxEngine: The system cannot find the file specified.`
- Implication: Docker Desktop is stopped on the Windows host. The live environment is not running containerized PostgreSQL at this moment.

### 4.3 Active Environment Variables (`.env`)
Inspection of `.env` (sanitized; secrets omitted):
- `DATABASE_URL`: `postgresql+psycopg2://savi_admin:***@127.0.0.1:5433/savi_master`
- `POSTGRES_HOST`: `127.0.0.1`
- `POSTGRES_PORT`: `5433`
- `POSTGRES_DB`: `savi_master`
- `POSTGRES_USER`: `savi_admin`
- `SAVI_POSTGRES_PORT`: `5433`
- `SAVI_POSTGRES_DB`: `savi_master`
- `SAVI_POSTGRES_USER`: `savi_admin`

### 4.4 Engine Lifecycle, Connection Pooling & Timeouts
Defined in [backend/src/eureka/core/database.py](file:///c:/Users/Priyanshu%20Patil/Documents/program01/savi/backend/src/eureka/core/database.py#L26-L71):
- **AsyncEngine (FastAPI Web Layer):**
  - Driver: `asyncpg` via `postgresql+asyncpg://`
  - `pool_size`: 20 (configurable via `POSTGRES_POOL_SIZE`)
  - `max_overflow`: 10 (configurable via `POSTGRES_MAX_OVERFLOW`)
  - `pool_timeout`: 30 seconds
  - `pool_pre_ping`: `True`
- **SyncEngine (Celery & Batch Layer):**
  - Driver: `psycopg2` via `postgresql+psycopg2://`
  - `pool_size`: 20
  - `max_overflow`: 10
  - `pool_timeout`: 30 seconds
  - `pool_pre_ping`: `True`
- **Connection Saturation Warning:**
  Each Python process instantiates both engines upon module import. If Uvicorn runs 4 workers and Celery runs 4 concurrency worker processes, the theoretical maximum connection count is:
  $$\text{Max Connections} = (4 \times (20 + 10)) + (4 \times (20 + 10)) = 240 \text{ connections}$$
  This exceeds PostgreSQL's default `max_connections = 100` and will lead to `FATAL: remaining connection slots are reserved for non-replication superuser connections`.

### 4.5 Alembic Migration & Schema Drift Audit
A forensic review of [backend/alembic/versions/](file:///c:/Users/Priyanshu%20Patil/Documents/program01/savi/backend/alembic/versions/) was conducted:

#### Revision History
1. `001_initial_schema.py` (2026-10-13): Creates 11 tables (`source_registry`, `ingestion_runs`, `raw_events`, `normalized_records`, `canonical_events`, `event_source_links`, `binding_decisions`, `fact_check_tickets`, `pillar_score_snapshots`, `human_review_actions`, `outbox_events`).
2. `002_copilot_audit.py` (2026-10-19): Adds 3 tables (`agent_runs`, `agent_tool_calls`, `copilot_feedback`).
3. `003_meeting_changes_foundation.py` (2026-10-22): Adds 8 tables (`district_positions`, `scheme_hoardings`, `clippings`, `social_posts`, `tv_clips`, `ticker_items`, `webauthn_credentials`, `transcript_segments`).
4. `004_text_search_and_extraction.py` (2026-10-28): Adds 4 tables (`extracted_entities`, `entity_mentions`, `extracted_relations`, `extraction_checkpoints`) and enables `pg_trgm` extension with GIN full-text indexes.

#### Critical Drift Discrepancies
- **Missing Domain Tables in Alembic:** Fourteen ORM models declared in `backend/src/eureka/models/orm.py` have never been added to Alembic migrations:
  `divisions`, `districts`, `district_aliases`, `district_adjacencies`, `departments`, `information_offices`, `users`, `report_parameters`, `report_periods`, `report_submissions`, `report_entries`, `entry_social_metrics`, `scoring_config_versions`.
- **Fatal Migration 004 Crash on Clean PostgreSQL:**
  In `004_text_search_and_extraction.py` (lines 96–103):
  ```sql
  CREATE INDEX IF NOT EXISTS ix_media_events_fts 
  ON media_events USING gin (to_tsvector('simple', coalesce(english_content, '')));
  ```
  Because `media_events` was defined in `backend/src/eureka/db/models.py` (under a separate `Base = declarative_base()`) and never created in migrations 001–003, running `alembic upgrade head` on a fresh database raises `psycopg2.errors.UndefinedTable: relation "media_events" does not exist`.
- **Bypassed Migrations in Initialization Script:**
  `backend/scripts/init_databases.py` (lines 177–178) runs:
  ```python
  Base.metadata.create_all(bind=engine)
  MediaEvent.metadata.create_all(bind=engine)
  ```
  This creates tables via SQLAlchemy metadata without recording version stamps in the `alembic_version` table. If Alembic is subsequently executed against this database, it will fail with `table already exists` errors.

---

## 5. Backend Reliability Risk Register

| ID | Severity | Category | Risk Description | Evidencing File & Line | Operational Impact | Recommended Remediation |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **BR-01** | **P0** | Schema / Migrations | Alembic migration 004 crashes on fresh DB due to missing `media_events` table. | `backend/alembic/versions/004_text_search_and_extraction.py:96-103` | Automated deployment to Linux Mint server will halt during database initialization. | Create migration `001_initial_schema` update or intermediate migration `003b_media_events` creating `media_events` before index creation. |
| **BR-02** | **P0** | Data Integrity | Ingestion CSV Adapter lacks deduplication / idempotent conflict handling. | `backend/src/eureka/quad_ingestion/csv_adapter.py:134-147` | If `ix_raw_events_source_hash` is unique, re-ingesting duplicate rows crashes with `IntegrityError`; if non-unique, duplicates pollute scoring. | Add `select(RawEvent.id).where(payload_hash == hash)` check or Postgres `ON CONFLICT DO NOTHING` in batch insertion. |
| **BR-03** | **P1** | Connection Exhaustion | Combined Async + Sync connection pool size (60 connections per process) exceeds PostgreSQL defaults. | `backend/src/eureka/core/config.py:72-75`, `backend/src/eureka/core/database.py:35, 60` | Under high concurrency or multiple Celery workers, PostgreSQL drops connections with `FATAL: remaining connection slots are reserved`. | Increase server `max_connections = 200` and configure PgBouncer connection pooling on the target host. |
| **BR-04** | **P1** | Data Divergence | Development SQLite fallback mechanism silently absorbs connection failures when enabled. | `backend/src/eureka/core/database.py:113-128, 157-172, 200-215` | If PostgreSQL blips during development/testing, writes divert to `eureka_db.db`, leaving the developer unaware of database downtime. | Restrict SQLite fallback strictly to unit test harness with explicit mock fixture; ensure production settings enforce `fail_fast`. |
| **BR-05** | **P2** | Transaction Hygiene | Redundant inner `session.commit()` calls inside `sync_db_context` and `get_async_db`. | `backend/src/eureka/conclusion/outbox_worker.py:284`, `backend/src/eureka/core/database.py:135, 221` | Sub-transactions commit early before outer block finishes, invalidating atomic rollback semantics on partial task failures. | Remove inner `session.commit()` inside workers; rely on context manager exit for boundary commit. |
| **BR-06** | **P2** | I/O Bottleneck | Rotational 2.5 TB HDD on Linux Mint host will throttle high-concurrency random read/write access. | Target Server Hardware Spec: 2.5 TB HDD | PostgreSQL default `random_page_cost = 1.1` causes query planner to favor nested loops and random index scans over sequential reads, causing high I/O wait. | Tune `postgresql.conf`: set `random_page_cost = 4.0`, `effective_io_concurrency = 2`, and place WAL/pg_wal on dedicated directory or fast partition if possible. |

---

## 6. Security Risk Register

| ID | Severity | Category | Vulnerability Description | Evidencing File & Line | Security Impact | Recommended Hardening |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **SEC-01** | **P0** | Credentials | Default static secrets present in source code and Docker compose files. | `backend/src/eureka/core/config.py:71, 79, 90`, `frontend/MCC/src/app/api/v1/copilot/[...path]/route.ts:12` | Anyone with repository access can forge JWT admin tokens or access default database ports. | Enforce mandatory environment variable injection without default fallback in production; reject startup if secrets match known defaults. |
| **SEC-02** | **P0** | Network Exposure | Docker Compose port bindings map database directly to `0.0.0.0`. | `docker/docker-compose.yml:10`, `backend/docker-compose.yml:11` | Exposes PostgreSQL port (5432/5433) to local LAN if firewall permits inbound traffic. | Explicitly bind ports to loopback only: `"127.0.0.1:5432:5432"` in Compose and target server configuration. |
| **SEC-03** | **P1** | Authorization | Default unauthenticated fallback in Edge Proxy handler defaults to State Admin. | `frontend/MCC/src/app/api/v1/copilot/[...path]/route.ts:46-52` | Unauthenticated requests in dev mode are granted `DG State Admin` clearance with `MH-01` scope. | Reject unauthenticated requests with HTTP 401 when running against production backend; disable default mock user fallback. |
| **SEC-04** | **P1** | Data in Transit | Database connection strings do not enforce TLS/SSL parameters (`sslmode`). | `backend/src/eureka/core/config.py:129-130, 148-149` | Unencrypted plaintext credentials and governance data over network if accessed outside local loopback. | Over SSH tunnel, traffic is protected by SSH crypto; for direct intra-server networking, append `?sslmode=verify-full`. |
| **SEC-05** | **P2** | Audit Trail | Human review and administrative actions do not cryptographically sign audit logs. | `backend/src/eureka/models/orm.py:248-264` | Malicious administrator or compromised credential could alter `human_review_actions` without tamper detection. | Implement cryptographic hash chaining (SHA-256 prev_hash) for administrative audit tables. |

---

## 7. Scoring and Domain-Correctness Audit

### 7.1 Authoritative 3-Pillar Formulation
The scoring calculation in [backend/src/eureka/scoring/scoring_engine.py](file:///c:/Users/Priyanshu%20Patil/Documents/program01/savi/backend/src/eureka/scoring/scoring_engine.py) was audited line-by-line:

```python
# 1. Volume Pillar (0 - 35 points, saturates at 300 releases)
volume_pts = round(35.0 * min(float(total_releases) / 300.0, 1.0), 2)

# 2. Sentiment Pillar (0 - 35 points, normalized from Net Sentiment Index [-1.0, 1.0])
sentiment_pts = round(((max(-1.0, min(1.0, net_sentiment)) + 1.0) / 2.0) * 35.0, 2)

# 3. Crisis SLA Pillar (0 - 30 points, resolution within 90 minutes)
# CRITICAL RULE: If total_rumors == 0, returns full 30.0 points
if total_rumors == 0:
    crisis_pts = 30.0
else:
    crisis_pts = round(min(1.0, float(crisis_ok) / float(total_rumors)) * 30.0, 2)

# Total Composite Score (0 - 100 points)
total_composite_score = round(volume_pts + sentiment_pts + crisis_pts, 2)
```

### 7.2 Domain Verification Findings
1. **TAT Removal Verified:**
   - In `CompositeScoringEngine.calculate_tat` (lines 58–60):
     ```python
     @staticmethod
     def calculate_tat(avg_turnaround_minutes: float) -> float:
         """Deprecated: TAT Speed Pillar removed per meeting changes."""
         return 0.0
     ```
   - In `compute_window_scores` (line 326), `tat_score` is hardcoded to `0.0`.
   - In total composite calculation (lines 190, 316–319), only Volume, Sentiment, and Crisis SLA are summed.
2. **Zero Rumors SLA Invariant:**
   - In `calculate_crisis_sla` (lines 93–96): If `total_rumors == 0`, the engine awards 30.0 points. This prevents penalizing tranquil districts that have no viral rumors.
   - Verified via unit test `test_crisis_sla_zero_rumors_critical_rule` in `backend/tests/test_scoring_engine.py`.
3. **District Aggregation Integrity:**
   - District rankings are computed across all 36 Maharashtra districts.
   - Verified that seed data scores produce identical outputs within $\pm 0.01$ tolerance against benchmark `expected_scores.csv` via unit test `test_all_36_districts_match_expected_scores`.

---

## 8. Server Migration Readiness Assessment

### 8.1 Target Host Hardware Profile
- **Host OS:** Linux Mint (Ubuntu LTS upstream base)
- **CPU:** 6-core Intel Xeon @ 2.5 GHz
- **RAM:** 12 GB DDR3 (Non-ECC / ECC unverified)
- **Storage:** 2.5 TB Rotational HDD (Single spindle / unverified RAID)
- **Access Protocol:** SSH through Cloudflare Zero Trust Tunnel (SSH only exposed; zero public ingress ports).

### 8.2 Memory & Disk Sizing Budget
With 12 GB Total RAM, the host can comfortably support PostgreSQL 16, Neo4j 5.x, and Redis 7 under the following allocation:

```
+----------------------------------------------------------------------------------------------------+
|                               TARGET SERVER MEMORY ALLOCATION BUDGET                               |
+------------------------------------+------------------+--------------------------------------------+
| Component / Service                | Allocated Memory | Justification                              |
+------------------------------------+------------------+--------------------------------------------+
| Linux Mint OS & System Overhead    | 1.5 GB           | Systemd, kernel pagecache, background daemons|
| PostgreSQL 16 (shared_buffers)     | 2.5 GB           | Authoritative shared buffer pool (~22% RAM)|
| PostgreSQL Dynamic work_mem Pool   | 1.5 GB           | 100 max connections * 16 MB work_mem        |
| PostgreSQL OS File Cache           | 3.0 GB           | Kernel filesystem pagecache for table data |
| Neo4j 5.x JVM Heap                 | 1.5 GB           | Graph traversal & Cypher execution        |
| Neo4j 5.x Pagecache                | 1.0 GB           | Graph store page cache                     |
| Redis 7.x                          | 512 MB           | Celery broker & result caching             |
| Cloudflared Tunnel Daemon          | 256 MB           | Multiplexed SSH tunnel runner              |
| Buffer / Free Headroom             | 240 MB           | Safety margin                              |
+------------------------------------+------------------+--------------------------------------------+
| TOTAL ALLOCATED                    | 12.0 GB          | 100% of physical capacity                  |
+------------------------------------+------------------+--------------------------------------------+
```

### 8.3 Recommended PostgreSQL 16 Configuration (`postgresql.conf`)
Tuned specifically for 12 GB RAM and a 2.5 TB rotational HDD:

```ini
# Memory Configuration
shared_buffers = 2560MB                  # 2.5 GB
effective_cache_size = 7680MB            # 7.5 GB
work_mem = 16MB
maintenance_work_mem = 512MB
max_connections = 100

# Write-Ahead Log (WAL) & Checkpoints
wal_buffers = 16MB
min_wal_size = 1GB
max_wal_size = 4GB
checkpoint_completion_target = 0.9

# Disk I/O & Query Planner Tuning for Rotational HDD (CRITICAL)
random_page_cost = 4.0                   # Keep at 4.0 for HDD; do NOT set to 1.1 (SSD only)
seq_page_cost = 1.0
effective_io_concurrency = 2             # Conservative for single mechanical spindle
default_statistics_target = 100

# Networking & Security
listen_addresses = '127.0.0.1'           # STRICT: Bind ONLY to loopback
port = 5432
password_encryption = scram-sha-256
```

### 8.4 Network Access & Tunnel Architecture
Under the specified deployment model, PostgreSQL is **never exposed to the public Internet**.
- On Linux Mint server: PostgreSQL listens exclusively on `127.0.0.1:5432`.
- Cloudflare Tunnel exposes **SSH only**.
- Remote Development Access: The development PC connects to PostgreSQL on the Mint server using an encrypted SSH Local Port Forwarding tunnel:
  ```bash
  # Forward local port 5433 to Mint server loopback port 5432 via Cloudflare SSH
  ssh -L 5433:127.0.0.1:5432 -o ProxyCommand="cloudflared access ssh --hostname ssh.yourdomain.com" user@mint-server
  ```
  This allows the development PC's existing `.env` (`PORT=5433`) to connect directly to the authoritative PostgreSQL database without changing port configurations.

---

## 9. Test Baseline and Coverage Gaps

### 9.1 Test Inventory & Execution Evidence
All test execution claims are backed by actual command execution in the current environment:

| Test Suite / Command | Total Collected | Executed | Passed | Failed | Skipped | Execution Time | Notes / Environmental Dependencies |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `uv run pytest backend/tests/test_database_safety.py` | 15 | 15 | 15 | 0 | 0 | 4.00s | Validates fail-fast in production, fallback rejection, and SQLite driver translation. |
| `uv run pytest backend/tests/test_scoring_engine.py ...` (4 modules) | 15 | 15 | 15 | 0 | 0 | 75.50s | Validates 35/35/30 weights, zero rumors SLA rule, fast-path routing, Devanagari numerals. |
| `uv run pytest backend/tests --collect-only` | 181 | 0 (Collect) | N/A | N/A | N/A | 39.42s | Discovered **181 tests** across 24 test modules in `backend/tests/`. |
| `cd frontend/MCC; npm test` | 84 | 84 | 84 | 0 | 0 | ~996ms | 84 passing tests across 22 test suites in Next.js presentation tier. |
| `cd frontend/MCC; npx tsc --noEmit` | N/A | Full | OK | 0 | 0 | ~4.2s | TypeScript strict compilation passed with zero errors. |

### 9.2 Critical Test Coverage Gaps
1. **Alembic Migration Rollback & Upgrade Drill:** No test validates `alembic upgrade head -> downgrade base -> upgrade head` against a real PostgreSQL 16 container.
2. **Concurrent Outbox Lock Verification:** No test verifies concurrent instances of `process_pending_outbox_batch` with `SKIP LOCKED` against a real multi-connection PostgreSQL instance.
3. **Backup Restoration Verification:** No automated script or test verifies that `pg_dump` output can be cleanly restored onto a blank target database without relation ordering or extension errors.

---

## 10. Prioritized Remediation Plan

```
+----------------------------------------------------------------------------------------------------+
|                                 PRIORITIZED REMEDIATION ROADMAP                                    |
+----+--------+------------------------------------+-------------------------------------------------+
| Pr | ID     | Remediation Task                   | Implementation Scope                            |
+----+--------+------------------------------------+-------------------------------------------------+
| P0 | REM-01 | Create Alembic Migration 005       | Add all 14 missing tables + media_events        |
| P0 | REM-02 | Repair Ingestion Idempotency       | Add ON CONFLICT DO NOTHING in raw_events ingest |
| P0 | REM-03 | Secrets & Credential Sanitization  | Remove hardcoded secrets; mandate env injection |
| P1 | REM-04 | Linux Mint Server Pre-Flight       | Install PostgreSQL 16 + contrib, tune config    |
| P1 | REM-05 | Configure Cloudflare SSH Tunnel    | Establish tunnel; test port forwarding (5433)   |
| P1 | REM-06 | Standardize DB Naming Split        | Choose eureka_master or savi_master uniformly   |
| P2 | REM-07 | Automated Daily pg_dump Backup     | Setup systemd timer with gzip & 30-day rotation |
| P2 | REM-08 | Connection Pool Tuning / PgBouncer | Configure PgBouncer on Linux Mint (pool 100)    |
| P3 | REM-09 | Audit Log Hash Chaining            | Implement SHA-256 tamper-evident review logs    |
+----+--------+------------------------------------+-------------------------------------------------+
```

---

## 11. Exact Migration Sequence with Validation Gates

```mermaid
flowchart TD
    G0["Gate 0: Target Server Pre-Flight & Tooling"] --> G1["Gate 1: Schema & Migration Harmonization"]
    G1 --> G2["Gate 2: Source Data Freeze & Export"]
    G2 --> G3["Gate 3: Target Server Import & Extensions"]
    G3 --> G4["Gate 4: SSH Tunnel & Ingress Verification"]
    G4 --> G5["Gate 5: Application Healthcheck & Cutover"]
```

### Stage 1: Target Server Preparation (Gate 0)
1. Verify Linux Mint OS packages:
   ```bash
   sudo apt update && sudo apt install -y postgresql-16 postgresql-contrib-16 curl
   ```
2. Apply tuned `postgresql.conf` (Section 8.3) and configure `pg_hba.conf` to allow local loopback scram-sha-256 access.
3. Create dedicated non-superuser role and database:
   ```bash
   sudo -u postgres psql -c "CREATE USER eureka_user WITH PASSWORD 'STRONG_RANDOMLY_GENERATED_PASSWORD';"
   sudo -u postgres psql -c "CREATE DATABASE eureka_master OWNER eureka_user;"
   sudo -u postgres psql -d eureka_master -c "CREATE EXTENSION IF NOT EXISTS \"uuid-ossp\";"
   sudo -u postgres psql -d eureka_master -c "CREATE EXTENSION IF NOT EXISTS pg_trgm;"
   ```
4. **Validation Gate 0:** Connect to `eureka_master` via `psql` locally on the Mint server; verify extensions exist via `\dx`.

### Stage 2: Schema Harmonization (Gate 1)
1. In the repository on `feature/database-migration` branch, generate Alembic migration `005_harmonize_all_domain_models.py` including `media_events` and all 14 domain tables.
2. Verify that running `alembic upgrade head` on a blank temporary database runs from revision 001 to 005 with exit code 0.
3. **Validation Gate 1:** Verify that `SELECT count(*) FROM information_schema.tables WHERE table_schema = 'public';` returns exactly 40 tables (26 existing + 14 added).

### Stage 3: Source Data Freeze & Export (Gate 2)
1. Halt any running ingestion workers on the development PC.
2. If Docker Desktop can be started on the PC:
   ```powershell
   docker exec -t savi-postgres-master pg_dump -U savi_admin -d savi_master --no-owner --no-privileges -F c -f /tmp/eureka_backup.dump
   docker cp savi-postgres-master:/tmp/eureka_backup.dump ./eureka_backup.dump
   ```
3. If Docker Desktop remains halted and database was maintained in SQLite (`eureka_db.db`), execute the verified database seeder directly against the new target:
   ```bash
   uv run python backend/scripts/init_databases.py
   uv run python backend/scripts/seed_demo_dashboard.py
   ```
4. Compute SHA-256 checksum of the exported dump file.
5. **Validation Gate 2:** Record dump file size and row counts per table.

### Stage 4: Target Server Import (Gate 3)
1. Transfer dump file to Linux Mint server via secure SCP over Cloudflare SSH tunnel.
2. Restore database:
   ```bash
   pg_restore -U eureka_user -d eureka_master --clean --if-exists --no-owner eureka_backup.dump
   ```
3. Mark Alembic state:
   ```bash
   uv run alembic stamp head
   ```
4. **Validation Gate 3:** Run `verify_databases_full.py` on the target database; assert 36 districts and all seed tables match.

### Stage 5: SSH Tunnel & Ingress Verification (Gate 4)
1. On the development PC, launch the persistent SSH tunnel:
   ```powershell
   ssh -N -L 5433:127.0.0.1:5432 -o ServerAliveInterval=30 user@mint-server
   ```
2. Test connection from development PC:
   ```powershell
   uv run python -c "from eureka.core.database import check_sync_db_health; print('Postgres Connected:', check_sync_db_health())"
   ```
3. **Validation Gate 4:** Must return `Postgres Connected: True`.

### Stage 6: Application Cutover & Monitoring (Gate 5)
1. Start FastAPI backend on development PC pointing to the forwarded tunnel port.
2. Trigger `/health` endpoint; verify `components.postgresql = "healthy"`.
3. Start Celery worker; observe outbox polling via `FOR UPDATE SKIP LOCKED`.
4. **Validation Gate 5:** Execute `test_scoring_engine.py` and `test_database_safety.py` against the forwarded production database.

---

## 12. Rollback and Disaster-Recovery Design

### 12.1 Immediate Rollback Procedure
If any fatal failure occurs during cutover:
1. Terminate the SSH forwarding tunnel on the development PC.
2. Revert `.env` on development PC to local configuration.
3. If Docker on the development PC is operable, restart local containers:
   ```powershell
   docker compose -f docker/docker-compose.yml up -d
   ```
4. If running in local demo mode, set `ALLOW_SQLITE_FALLBACK=True` to immediately restore read-only operations from `eureka_db.db`.
5. Expected Recovery Time Objective (RTO): $< 5\text{ minutes}$.
6. Recovery Point Objective (RPO): 0 data loss (read-only state during migration window).

### 12.2 Automated Target Server Backup Routine
Once migrated, the Linux Mint server must execute an automated, scheduled daily backup:

```bash
#!/usr/bin/env bash
# /opt/eureka/scripts/backup_postgres.sh
set -euo pipefail

BACKUP_DIR="/var/backups/eureka/postgres"
TIMESTAMP=$(date +"%Y%m%d_%H%M%S")
BACKUP_FILE="${BACKUP_DIR}/eureka_master_${TIMESTAMP}.dump"

mkdir -p "${BACKUP_DIR}"

# Execute custom-format compressed pg_dump
pg_dump -U eureka_user -h 127.0.0.1 -p 5432 -d eureka_master -F c -b -v -f "${BACKUP_FILE}"

# Enforce 30-day retention policy
find "${BACKUP_DIR}" -type f -name "eureka_master_*.dump" -mtime +30 -delete

echo "[$(date)] Backup completed successfully: ${BACKUP_FILE}"
```

Installed as a systemd timer running nightly at 02:00 IST.

---

## 13. Open Questions and Assumptions Requiring Operator Confirmation

1. **Target Server Architecture:** Will PostgreSQL run as a native `systemd` service on Linux Mint (`/usr/lib/postgresql/16/bin/postgres`) or inside a Docker container on the Mint server?  
   *Architecture Recommendation:* Run PostgreSQL **natively via systemd** on Linux Mint to maximize disk I/O performance on the rotational HDD and eliminate Docker volume virtualization overhead.
2. **Database Naming Canonicalization:** Should the authoritative production database be named `eureka_master` or `savi_master`?  
   *Architecture Recommendation:* Canonicalize to `eureka_master` across all `.env`, code references, and Compose files to permanently resolve naming split.
3. **Target Server User & Path:** What is the SSH username, home path, and internal IP / Cloudflare hostname for the Linux Mint server?
4. **State of Development Docker Data:** When Docker Desktop was last running, was the authoritative seed data committed to the Docker named volume `postgres_data`, or does the canonical data currently reside in `eureka_db.db` and the CSV seed files in `backend/seed_data`?
5. **HDD Partitioning Scheme:** On the 2.5 TB HDD, is there an SSD boot partition for the OS (e.g., 256GB SSD + 2.5TB HDD), or is the entire OS on the rotational drive? If an SSD is present, PostgreSQL's WAL (`pg_wal`) should reside on the SSD.

---

## 14. Implementation Recommendation

### First Safe Task to Execute
> [!IMPORTANT]
> **DO NOT modify the `main` branch or start moving server files immediately.**
>
> The first safe, verified engineering task is:
> 1. Create a dedicated working branch:
>    ```bash
>    git checkout -b chore/database-migration-preparation
>    ```
> 2. Construct the missing Alembic migration (`005_harmonize_all_domain_models.py`) to register `media_events` and the 14 un-migrated ORM domain tables into Alembic.
> 3. Verify the migration cleanly upgrades and downgrades on a temporary SQLite/Postgres test database before touching any target server infrastructure.
> 4. Obtain operator confirmation on Open Questions 1, 2, and 3 above.

---
*End of Report `EUREKA-AUDIT-2026-001`.*
