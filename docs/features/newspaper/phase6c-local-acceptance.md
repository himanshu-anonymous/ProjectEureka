# Local integration and security acceptance

For server setup and backend-team handover, see the [Deployment Guide](deployment-guide.md).

This checkpoint exercises the completed Newspaper feature independently of the project server. Phase 7 intelligence features are deferred. The local test environment uses disposable Docker PostgreSQL 16 and Redis 7 containers on loopback, a local FastAPI process, real Celery Beat and workers, a private key-pinned SSH2/SFTP simulator and an isolated production build of MCC. The stored pilot database, source newspapers and remote GPU output archives remain separate.

The scanned-page worker is the existing deterministic mock, which is explicitly identified in the database and excluded from the reader text and search endpoints. A separate real PDF text-layer fixture exercises native extraction with actual rendering and search. The completed pilot provides the genuine remotely extracted Marathi OCR evidence. No PaddleOCR or other OCR inference runs on the laptop.

## Verified coverage

| Area | Evidence |
|---|---|
| Acquisition | Officer cookie-authenticated upload through the production Next.js proxy, PDF validation, duplicate issues, SFTP public-key authentication and scheduled ZIP receipt. PDF and ZIP are covered for both acquisition paths by the earlier PostgreSQL-backed Phase 6B tests. |
| Processing | Real Redis broker, Celery Beat schedule, separate control and OCR workers, persisted PostgreSQL outbox, native extraction and deterministic scanned-page lifecycle. |
| Storage and rendering | A verified image for every test physical page, SHA-256 consistency through the reader API, private paths, preview regression coverage and failure recovery. |
| Search | Native text search in the live acceptance stack, stored Marathi exact search from the pilot and PostgreSQL trigram search regression tests. |
| User access | Administrator upload and operations access, district-scoped Collector/DIO reads, cross-district rejection, malformed and duplicate upload handling, unauthenticated and invalid-token rejection, cross-origin mutation denial, mock text exclusion. |
| Database | PostgreSQL migration upgrade/downgrade, transaction and schema safety, SQLite development fallback and production SQLite rejection. |
| Frontend | All 142 tests, production Next.js build and TypeScript compilation of 41 routes, actual HTTP calls through the built Newspaper proxy. |

The corrected full backend Newspaper and database-safety run passed 191 tests with two skips. The older broker roundtrip was subsequently enabled on its dedicated Redis port and passed after scoping the test dispatch to its own edition. The optional Document AI import, skipped in the workstation Python environment, passed in the existing Linux worker image with current backend source mounted read-only and networking disabled. All 38 migration tests passed, as did three existing shared API authorization regression tests. The production CORS and transient-lock regression tests passed separately. The final live acceptance also deliberately held a page row lock during a real duplicate broker delivery, observed Celery retry the delivery, then verified completion reconciliation without a second extraction attempt.

The existing pilot was independently checked through its authenticated API. All five completed editions and all 62 physical page images passed image checksum and text delivery validation. The results include 61 PaddleOCR pages containing Devanagari and one native PDF text page. Exact Marathi searches returned three Lokmat hits, three Loksatta hits and one Maharashtra Times hit for the previously verified terms. This confirms stored-result delivery and search; OCR transcription accuracy has not been measured against ground truth.

## Defects corrected during acceptance

- Real broker delivery could race the outbox dispatch transaction. A worker seeing a locked page formerly acknowledged the delivery and waited for stale-dispatch recovery. The worker now issues bounded Celery retries for transient claim-lock contention. The page attempt counter is unaffected until the actual claim succeeds; completed pages remain idempotent.
- The unauthenticated shared development token endpoint is now restricted to explicit development and test environments. Production tokens must have an expiration. When the production Newspaper feature is enabled, the API rejects the default or short JWT signing secret.
- The production deployment binds published PostgreSQL, Redis, Neo4j and FastAPI ports to server loopback. The production Newspaper API permits only explicitly trusted browser CORS origins; the same-origin MCC proxy works without a cross-origin allowlist.
- Test isolation was corrected for clean dependency imports, the broker-only regression avoids contacting an unrelated result backend, the legacy Redis roundtrip scopes dispatch to its own edition, the legacy no-render test explicitly disables rendering and native extraction, and the optional Document AI import is tested separately.

## Local replay

Use Docker containers dedicated to this acceptance suite. Expose PostgreSQL only on `127.0.0.1:5433` with two fresh disposable databases, `eureka_migration_disposable` for migration and regression tests and `eureka_acceptance_live` for the live stack. Expose Redis only on `127.0.0.1:6381`. Redis DBs 2 and 3 are reserved for the live broker and result store; DBs 0 and 1 support regression tests. The legacy isolated broker check expects a separate Redis on `127.0.0.1:6389` and flushes its test database. Never point these tests at the existing pilot or a project production database.

Set `EUREKA_TEST_DB_URL` to the disposable migration database, `EUREKA_TEST_REDIS_URL=redis://127.0.0.1:6381/0`, and set the Python path to the backend source and the isolated newspaper worker packages. Test credentials belong in the invoking process environment.

From `backend/` run the Newspaper regression tests, `tests/test_database_safety.py` and `tests/test_alembic_migrations.py`. Run the migration suite separately because it intentionally resets its disposable test schema.

Build MCC in an isolated source directory with installed dependencies, `BACKEND_URL=http://127.0.0.1:8546`, `NEWSPAPER_INTEGRATION_ENABLED=true`, `NEXT_PUBLIC_NEWSPAPER_ENABLED=true`, and `NEWSPAPER_DEV_AUTH_BRIDGE_ENABLED=false`. Run the live test against the fresh acceptance database using:

```powershell
$env:EUREKA_LOCAL_STACK_TEST = '1'
# Supply the actual disposable local database DSN using the test credential.
$env:EUREKA_LOCAL_STACK_DB_URL = '<disposable PostgreSQL DSN for eureka_acceptance_live>'
$env:EUREKA_LOCAL_STACK_FRONTEND_DIR = '<absolute path to the isolated MCC build>'
.venv/Scripts/python.exe -m pytest tests/test_newspaper_local_stack.py -q
```

The test starts and stops its own API, workers, Beat scheduler, SFTP server and frontend processes. It uses the real production FastAPI routes and production-built MCC proxy with a locally generated signing key. The test worker uses Windows Celery's solo pool and deterministic mock extraction. Actual Linux GPU processing, live publisher SFTP and the official identity provider are server acceptance items.

## Security release dependencies

The Newspaper service and proxy enforce role permissions, canonical district scope, image/text ownership, safe upload validation and same-origin cookie mutations. The broader platform integration still needs production identity issuance, secure frontend signing secrets, elimination of shared unsigned-cookie session upgrades, review of WebAuthn authorization and login abuse protection. In particular, the existing Copilot proxy signs a shared backend token even when its officer identity is missing or unsigned. Do not supply its frontend process with the production API signing secret before that token issuance path has been corrected. This is an existing shared-platform security dependency and requires platform-owner acceptance.

The production server remains the acceptance target for authentic GPU OCR, publisher delivery, real officer sign-in, Linux worker process behavior and HTTPS ingress. Local success establishes the integration contract and tested failure behavior for the development environment.
