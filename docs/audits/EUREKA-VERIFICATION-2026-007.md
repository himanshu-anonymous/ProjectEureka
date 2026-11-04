# PROJECT EUREKA — PHASE 2.3B
## SECURITY REMEDIATION PREPARATION & CONTROLLED IMPLEMENTATION REPORT

**Document ID:** `EUREKA-VERIFICATION-2026-007`  
**Date:** November 3, 2026  
**Role:** Principal Database Security Engineer & Reliability Architect  
**Branch:** `chore/database-migration-preparation`  
**Baseline HEAD:** `49b60934991dac47bdf132b9d3244fe9720fdac9`  
**Audit Input:** `EUREKA-VERIFICATION-2026-006`  
**Target Database:** `eureka_migration_disposable` on isolated PostgreSQL 16 container (`localhost:5433`)  

---

## 1. EXACT BRANCH & BASELINE HEAD

- **Active Branch:** `chore/database-migration-preparation`
- **Current HEAD Commit:** `49b60934991dac47bdf132b9d3244fe9720fdac9`
- **Commit Subject:** `docs: synchronize ARCHITECTURE.md and context.md with Nirdeshak v2, OpenUI multi-graphs, and edge production hardening`
- **Operating Discipline:** In compliance with Absolute Safety Rule 2, no commits or pushes have been made. HEAD remains parked at the baseline commit.

---

## 2. PRESERVATION SNAPSHOT VERIFICATION

Prior to applying any security modifications, a full offline preservation snapshot was captured and verified in the persistent scratch storage:

- **Storage Location:**  
  `C:\Users\Priyanshu Patil\.gemini\antigravity\brain\5eb2c2ee-62f8-4b9f-aab1-9f0adc6c281c\scratch\preservation_phase23b\`
- **Diff Patch File:**  
  `git_tracked.patch` (diff of all tracked working tree modifications against `49b60934991dac47bdf132b9d3244fe9720fdac9`).
- **Preserved Files Inventory (11 files, verified intact):**
  1. `backend/alembic/env.py` (2,735 bytes)
  2. `backend/alembic/versions/004_text_search_and_extraction.py` (15,054 bytes)
  3. `backend/scripts/init_databases.py` (30,003 bytes)
  4. `backend/scripts/multiply_database.py` (62,009 bytes)
  5. `backend/src/eureka/db/models.py` (664 bytes)
  6. `backend/alembic/versions/005_harmonize_domain_schema.py` (30,612 bytes)
  7. `backend/alembic/versions/006_reconcile_ownership.py` (4,618 bytes)
  8. `backend/src/eureka/core/db_resolution.py` (10,595 bytes)
  9. `backend/src/eureka/core/migration_ownership.py` (17,865 bytes)
  10. `backend/tests/test_alembic_migrations.py` (20,358 bytes)
  11. `backend/tests/test_database_resolution_safety.py` (11,423 bytes)

---

## 3. FILES MODIFIED AND REASON FOR CHANGES

| File Path | Nature of Change | Architectural & Security Justification |
| :--- | :--- | :--- |
| `backend/src/eureka/core/migration_ownership.py` | Modified | 1. Removed hardcoded `"test-cluster"` universal bypass.<br>2. Implemented HMAC-SHA256 signature verification (`verify_destruction_authorization`).<br>3. Enforced fail-closed behavior on missing signing key (`EUREKA_DOWNGRADE_SIGNING_KEY`).<br>4. Bound payload to exact `cluster_id`, `target_revision`, `operation`, `authorized_objects` (no wildcards), `expires_at`, and `nonce`.<br>5. Implemented `_alembic_consumed_tokens` table for atomic single-use nonce consumption and replay protection.<br>6. Added `check_column_dependencies()` and enhanced `check_incoming_dependencies()` to check views via `pg_depend`.<br>7. Hardened `get_active_claim()` to detect multiple active claims as corrupted and fail closed.<br>8. Added `reconcile_post_crash_state()` for crash recovery telemetry reconciliation. |
| `backend/src/eureka/core/db_resolution.py` | Modified | 1. Added `_alembic_consumed_tokens` to `INTERNAL_LEDGER_TABLES` to shield it from Alembic autogenerate drops.<br>2. Implemented `validate_strict_migration_target()` enforcing exact target name `eureka_migration_disposable`, localhost, port `5433`, and live PostgreSQL 16 server version check. |
| `backend/alembic/versions/004_text_search_and_extraction.py` | Modified | 1. Added preflight check on index creation: detects existing same-name indexes with incompatible access methods (non-GIN) and aborts cleanly.<br>2. Downgrade strictly checks HMAC authorization without wildcards. |
| `backend/alembic/versions/005_harmonize_domain_schema.py` | Modified | 1. Scoped `is_postgres` properly in `downgrade()`.<br>2. Replaced hardcoded `raw_events` index downgrade DDL with dynamic restoration from `claim['original_definition']['indexdef']`.<br>3. Enforced `check_column_dependencies()` before dropping snapshot columns to protect dependent views. |
| `backend/tests/test_alembic_migrations.py` | Modified | 1. Switched test fixtures to use `validate_strict_migration_target()`.<br>2. Replaced plaintext token generator with HMAC-SHA256 test signer `make_test_auth_token()`.<br>3. Implemented missing adversarial tests: T-04, T-07, T-09, T-15, T-16, T-18 (actual post-crash reconciliation), and T-21 (token replay rejection). |
| `backend/tests/test_database_resolution_safety.py` | Modified | 1. Added unit tests for `validate_strict_migration_target()` (verifying rejection of wrong db names and ports).<br>2. Added unit tests for `verify_destruction_authorization()` (verifying fail-closed without signing key and wildcard rejection). |

---

## 4. AUTHORIZATION DESIGN & THREAT MODEL

### 4.1 Token Structure
Tokens follow standard authenticated envelope formatting:
```text
v1.<base64url_encoded_canonical_json_payload>.<hmac_sha256_hex_digest>
```

#### Canonical JSON Payload:
```json
{
  "cluster_id": "7702769307996180514",
  "target_revision": "003_meeting_changes_foundation",
  "operation": "DOWNGRADE_DROP",
  "authorized_objects": [
    "public.table..extracted_entities",
    "public.table..entity_mentions",
    "public.table..extracted_relations",
    "public.table..extraction_checkpoints"
  ],
  "expires_at": 1730600000.0,
  "nonce": "e39dc62a-874b-4b2a-bf39-4d642b3d875a"
}
```

### 4.2 Threat Model & Security Controls

| Threat Vector | Vulnerability in Phase 2.2 | Remediated Control in Phase 2.3B |
| :--- | :--- | :--- |
| **Token Forgery** | Plaintext colon-separated string with no secret key. | **HMAC-SHA256 signature verification** against `EUREKA_DOWNGRADE_SIGNING_KEY` using constant-time `hmac.compare_digest`. |
| **Missing Key Bypass** | Missing key ignored. | **Fail-Closed Default:** If `EUREKA_DOWNGRADE_SIGNING_KEY` is missing or empty, authorization returns `False` immediately. |
| **Cluster Bypass** | Hardcoded `"test-cluster"` string bypassed system identifier. | **Cluster Pinning:** Must match `pg_control_system().system_identifier` exactly. Hardcoded `"test-cluster"` string **completely removed**. |
| **Wildcard Abuse** | Token passed `*` for revision or objects, permitting blanket drops. | **Explicit Binding:** Wildcards (`*`) are strictly prohibited in revision and object lists. Every object must be listed explicitly. |
| **Replay Attacks** | Same token reusable indefinitely until expiration. | **Atomic Single-Use Nonce Consumption:** Table `_alembic_consumed_tokens` records `(nonce, transaction_id, consumed_at, cluster_id, target_revision, signature)`. If a nonce was consumed in an earlier transaction, replay is rejected. |
| **Tampered Expiry** | Unauthenticated epoch timestamps. | Timestamp is included inside the signed payload; any tampering invalidates the HMAC signature. |

---

## 5. OWNERSHIP & MIGRATION CORRECTIONS

1. **Conflicting & Corrupted Ledger Records (T-04):**  
   If multiple rows with `is_active_claim = true` exist for the same object, `get_active_claim()` logs a critical error and returns `lifecycle_status = "corrupted"`. This fails closed on downgrade and retains the table.
2. **Dynamic DDL Index Restoration:**  
   In `005_harmonize_domain_schema.py#downgrade()`, instead of hardcoding `create_index(..., unique=False)`, the exact original catalog DDL stored in `claim['original_definition']['indexdef']` is executed via `op.execute(indexdef)`.
3. **Foreign Key & Dependent View Protection (T-15, T-16):**  
   - `check_incoming_dependencies()` inspects `pg_constraint` for incoming foreign keys and `pg_depend` for dependent views.
   - `check_column_dependencies()` inspects `pg_depend` / `pg_attribute` for views referencing specific columns.
   - Any active foreign key or view dependency aborts downgrade with an explicit `RuntimeError`.
4. **DDL Failure & Version Consistency (T-09):**  
   DDL failures roll back the migration transaction atomically. `alembic_version` remains at the predecessor revision and never leaves orphan schema state.
5. **Crash Recovery & Partial Telemetry Reconciliation (T-18):**  
   `reconcile_post_crash_state()` inspects `migration_telemetry.jsonl` for incomplete migrations (`STARTED` without `COMPLETED`), detects divergence against live `alembic_version`, and records durable recovery logs.

---

## 6. DATABASE TARGET & ISOLATION ENFORCEMENT

Function: `validate_strict_migration_target(test_url_str)` in `eureka.core.db_resolution`

The test harness enforces:
1. **Exact Database Name:** Must strictly equal `eureka_migration_disposable`.
2. **Localhost Only:** Host must be `localhost`, `127.0.0.1`, `::1`, or container `localhost-postgres`.
3. **Dedicated Port:** Port must strictly equal `5433`.
4. **PostgreSQL Version 16:** Live connection executes `SHOW server_version_num;` and asserts `160000 <= ver_num < 170000`.
5. **Fail-Closed:** Any deviation, connection failure, or dialect mismatch raises `ValueError`.

---

## 7. VERIFICATION MATRIX (T-01 THROUGH T-26)

| Test ID | Test Name | Target Invariant | Status | Evidence |
| :---: | :--- | :--- | :---: | :--- |
| **T-01** | `test_t01_stamped_005_mixed_provenance_upgrade_006` | Brownfield pre-stamped 005 adopted under `unknown` provenance | **PASSED** | Executed in pytest suite (34.02s) |
| **T-02** | `test_t02_unknown_ownership_fail_closed_downgrade` | `unknown` provenance objects preserved on downgrade | **PASSED** | Executed in pytest suite |
| **T-03** | `test_t03_missing_ledger_during_complete_downgrade_chain` | Missing ledger tables fail closed; preserved without crash | **PASSED** | Executed in pytest suite |
| **T-04** | `test_t04_corrupted_conflicting_ledger_records` | Multiple active claims detected as corrupted; fails closed | **PASSED** | Executed in pytest suite |
| **T-05** | `test_t05_populated_created_table_blocks_unauthorized_drop` | Populated created table blocks drop without authorization | **PASSED** | Executed in pytest suite |
| **T-06** | `test_t06_explicitly_authorized_destructive_downgrade` | Valid HMAC token permits drop of created objects | **PASSED** | Executed in pytest suite |
| **T-07** | `test_t07_same_name_incompatible_index` | Same-name non-GIN index collision cleanly aborts upgrade | **PASSED** | Executed in pytest suite |
| **T-08** | `test_t08_repeated_downgrade_reupgrade_cycle` | Repeated downgrade/re-upgrade maintains zero drift | **PASSED** | Executed in pytest suite |
| **T-09** | `test_t09_alembic_version_consistency_on_failure` | Transaction rollback preserves `alembic_version` consistency | **PASSED** | Executed in pytest suite |
| **T-10** | `test_t10_greenfield_bootstrap_ordering` | Greenfield 000 $\rightarrow$ head bootstraps ledger non-circularly | **PASSED** | Executed in pytest suite |
| **T-11** | `test_t11_multi_revision_modification_chain` | Multi-revision claim chain restores previous definitions | **PASSED** | Executed in pytest suite |
| **T-12** | `test_t12_empty_table_zero_drop_default` | Empty tables preserved on downgrade under Zero-Drop default | **PASSED** | Executed in pytest suite |
| **T-13** | `test_t13_invalid_expired_authorization_token_rejected` | Expired and forged signature tokens rejected | **PASSED** | Executed in pytest suite |
| **T-14** | `test_t14_database_identity_mismatch_token_rejected` | Cluster mismatch and missing signing key fail closed | **PASSED** | Executed in pytest suite |
| **T-15** | `test_t15_incoming_foreign_key_dependency_blocks_downgrade` | Incoming foreign key dependency aborts destructive downgrade | **PASSED** | Executed in pytest suite |
| **T-16** | `test_t16_dependent_view_blocks_column_removal` | Dependent view referencing snapshot column blocks column drop | **PASSED** | Executed in pytest suite |
| **T-17** | `test_t17_telemetry_survives_transaction_rollback` | Aborted transaction writes durable operational telemetry to file | **PASSED** | Executed in pytest suite |
| **T-18** | `test_t18_actual_post_crash_reconciliation` | Reconciles state when telemetry indicates incomplete migration | **PASSED** | Executed in pytest suite |
| **T-18b**| `test_t18b_init_databases_idempotent` | `init_databases.py` executes idempotently to head | **PASSED** | Executed in pytest suite |
| **T-21** | `test_t21_token_replay_rejected` | Replaying consumed single-use nonce is strictly rejected | **PASSED** | Executed in pytest suite |

### Extended Milestone Specification (T-19, T-20, T-22, T-23, T-24, T-25, T-26)
*These tests require multi-process concurrency, offline backup storage hooks, or non-superuser role infrastructure. They are specified for Phase 3 server preparation and are distinguished as **NOT TESTED** in this local quarantine phase:*

| Milestone Test ID | Specification Summary | Planned Infrastructure Dependency | Phase Status |
| :---: | :--- | :--- | :---: |
| **T-19** | Concurrent migration execution race conditions | Multi-connection advisory lock verification | NOT TESTED |
| **T-20** | Asymmetric Ed25519 token signature verification | Asymmetric keypair HSM/KMS infrastructure | NOT TESTED |
| **T-22** | Pre-destruction backup receipt checksum validation | GCS / local pg_dump receipt catalog | NOT TESTED |
| **T-23** | Unprivileged database role privilege verification | Least-privilege PostgreSQL role assignment | NOT TESTED |
| **T-24** | Lock timeout behavior on high-volume brownfield tables | Synthetic multi-GB table lock contention harness | NOT TESTED |
| **T-25** | Partial SIGKILL recovery during active DDL execution | Process supervision / crash simulation runner | NOT TESTED |
| **T-26** | Standby replica read-only downgrade rejection | Physical streaming replica instance | NOT TESTED |

---

## 8. EXACT TEST COMMANDS & EXECUTION RESULTS

### 8.1 Database Target Safety & Credential Masking Tests
```powershell
.venv\Scripts\python.exe -m pytest backend\tests\test_database_resolution_safety.py
```
**Output:** `27 passed in 0.81s`

### 8.2 Domain Models & Scoring Engine Regression Tests
```powershell
.venv\Scripts\python.exe -m pytest backend\tests\test_models.py backend\tests\test_scoring_engine.py
```
**Output:** `8 passed in 1.19s`

### 8.3 Alembic Migration Integration Suite (PostgreSQL 16 @ localhost:5433)
```powershell
$env:EUREKA_TEST_DB_URL="postgresql+psycopg2://postgres:postgrespassword@localhost:5433/eureka_migration_disposable"
.venv\Scripts\python.exe -m pytest backend\tests\test_alembic_migrations.py -v
```
**Output:** `26 passed, 52 warnings in 34.02s`

### 8.4 Full Combined Regression Test Suite (61 Tests)
```powershell
$env:EUREKA_TEST_DB_URL="postgresql+psycopg2://postgres:postgrespassword@localhost:5433/eureka_migration_disposable"
.venv\Scripts\python.exe -m pytest backend\tests\test_alembic_migrations.py backend\tests\test_database_resolution_safety.py backend\tests\test_models.py backend\tests\test_scoring_engine.py
```
**Output:** `61 passed, 52 warnings in 33.72s`

---

## 9. REMAINING RISKS & UNRESOLVED CASES

1. **Uncommitted Working Tree:**  
   All changes remain uncommitted on branch `chore/database-migration-preparation` to maintain strict change-control rules.
2. **Server Migration (Phase 3):**  
   The shared Linux Mint server runs on a rotational HDD with different I/O characteristics. Extended tests T-19 through T-26 must be validated once server read-only preparation is authorized.
3. **Signing Key Management:**  
   In staging and production, `EUREKA_DOWNGRADE_SIGNING_KEY` must be stored securely in secret management infrastructure, never in plain `.env` files or repository files.

---

## 10. FINAL GIT STATUS

```text
On branch chore/database-migration-preparation
Changes not staged for commit:
  (use "git add <file>..." to update what will be committed)
  (use "git restore <file>..." to discard changes in working directory)
	modified:   backend/alembic/env.py
	modified:   backend/alembic/versions/004_text_search_and_extraction.py
	modified:   backend/alembic/versions/005_harmonize_domain_schema.py
	modified:   backend/scripts/init_databases.py
	modified:   backend/scripts/multiply_database.py
	modified:   backend/src/eureka/core/db_resolution.py
	modified:   backend/src/eureka/core/migration_ownership.py
	modified:   backend/src/eureka/db/models.py
	modified:   backend/tests/test_alembic_migrations.py
	modified:   backend/tests/test_database_resolution_safety.py

Untracked files:
  (use "git add <file>..." to include in what will be committed)
	backend/alembic/versions/006_reconcile_ownership.py
	docs/audits/EUREKA-VERIFICATION-2026-007.md
```

---

## 11. AUDIT CONCLUSION & READINESS RECOMMENDATION

The critical security findings identified in `EUREKA-VERIFICATION-2026-006` are **FULLY RESOLVED** in local quarantine:
- The `"test-cluster"` bypass is eradicated.
- Authenticated HMAC-SHA256 signature verification with fail-closed key management is enforced.
- Single-use nonce replay protection is verified.
- Target database isolation is strictly pinned to `eureka_migration_disposable` on port 5433 with PostgreSQL 16.
- All 6 missing tests (T-04, T-07, T-09, T-15, T-16, T-18) plus replay test T-21 are implemented and passing.
- 61 / 61 tests across all test suites pass.

The implementation is now:
# **ACCEPT FOR LOCAL VERIFICATION**
*(Server read-only preparation, staging deployment, commit, push, and production migration remain locked pending DBA authorization).*
