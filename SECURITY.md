# Information Security Policy
## Directorate General of Information and Public Relations (DGIPR)
### Government of Maharashtra
**System:** Project EUREKA (comprising the **SAVI Platform** backend engine and **Maha-Command Center (MCC)** operator frontend)  
**Document Ref:** DGIPR-EUREKA-POL-SEC-2026-V3.1  
**Classification:** Internal / Official Sensitive (Do NOT publish unredacted internal topology, port maps, or infrastructure details to public repositories)  
**Effective Date:** December 2026  
**Review Cycle:** Annual (or upon major architectural/threat change)  
**Version:** 3.1.0 (Audit-Aligned Normative Policy & Repository-Verified Evidence Baseline)  
**Release Verdict:** Governance Baseline Approved with Conditions — **Not Production-Ready Until All `REQUIRED BEFORE PROD` Controls Are Implemented and Verified**

---

## 1. Security Principles & Normative Language

### 1.1 Normative Requirement Keywords
The key words **"MUST"**, **"MUST NOT"**, **"REQUIRED"**, **"SHALL"**, **"SHALL NOT"**, **"SHOULD"**, **"SHOULD NOT"**, **"RECOMMENDED"**, **"MAY"**, and **"OPTIONAL"** in this document are to be interpreted as described in **RFC 2119**:
- **MUST / MUST NOT:** Mandatory security control; non-compliance blocks production release unless covered by a time-bounded formal exception (Section 13.2).
- **SHOULD / SHOULD NOT:** Recommended control; deviations require documented architectural justification.
- **MAY:** Optional control permitted within policy bounds.

### 1.2 Core Architectural Security Principles
1. **Zero-Trust Verification:** Network location, client UI state, and LLM system prompts MUST NOT be trusted as authorization boundaries. Every request MUST be authenticated, authorized, and validated server-side.
2. **Fail-Closed Enforcement:** Security dependencies (JWT revocation store, authorization gates, malware scanners, database TLS) MUST fail closed (`HTTP 503` / `403` / quarantine) upon failure or timeout.
3. **Defense-in-Depth:** Tenant isolation across Maharashtra's 36 districts MUST be enforced simultaneously at the API Gateway, application domain layer, PostgreSQL Row-Level Security (RLS), Neo4j query repositories, vector namespaces, and object storage ACLs.
4. **Principle of Least Privilege (PoLP):** Every human principal and service account MUST receive only the minimum permissions and geographic scope required for its designated role.
5. **Separation of Policy and Identity Data:** Security policies MUST define roles, capabilities, and cryptographic validation rules—never hardcoded personal names, political officeholder details, or physical street addresses.
6. **Public Exposure Minimization:** Public-facing repository files (such as `SECURITY.md`) MUST contain only sanitized control summaries and responsible disclosure instructions; internal port numbers, datacenter locations, and network topologies MUST remain restricted to internal governance documentation.

---

## 2. Roles and Responsibilities

### 2.1 Governance & Operational Accountability
1. **Directorate Leadership (Executive Board):** The Director General & Chief Secretary, DGIPR holds ultimate fiduciary and statutory accountability for information security across Project EUREKA.
2. **Chief Information Security Officer (CISO) & IT Division:** MUST maintain this policy, enforce CI/CD security gates, operate SIEM telemetry and immutable audit archives, manage cryptographic key custody, conduct quarterly firewall/RBAC reviews, and coordinate STQC / CERT-In empanelled audits.
3. **System Owners (Platform Lead, DBA, AI/ML Lead, Frontend Lead):** MUST implement and verify technical controls in their respective subsystems and maintain evidence in the Control-to-Evidence Matrix (Section 14).
4. **District Collectors / District Magistrates (`MH-01` to `MH-36`):** Accountable for executive Crisis SLA sign-off within their assigned district, safeguarding FIDO2 hardware authenticators, and reporting suspected compromise immediately.
5. **District Information Officers (`DIO Desk`) & Divisional Deputy Directors (`DIV-*`):** Accountable for credential hygiene, local press-release drafting/clipping curation, and adherence to multi-charge scope boundaries.

### 2.2 Statutory & Regulatory Alignment
Project EUREKA MUST comply with:
- **Digital Personal Data Protection Act, 2023 (DPDPA)**
- **Information Technology Act, 2000** & IT (Amendment) Act, 2008 (Sections 43A, 66, 70, 70B, 72A)
- **CERT-In Cyber Security Directions (2022)** under Section 70B(6)
- **ISO/IEC 27001:2022** & **ISO/IEC 27002:2022**
- **GIGW 3.0** (Guidelines for Indian Government Websites & Applications)
- **OWASP Top 10 (2021)** & **OWASP Top 10 for LLM Applications (2025)**

---

## 3. System Scope, Data Classification & Data Residency

### 3.1 Canonical System Scope
**Project EUREKA** encompasses two tightly coupled subsystems:
1. **SAVI Platform (Backend & Intelligence Engine):** FastAPI REST/SSE APIs (`eureka.api`), Celery workers, Redis brokers, PostgreSQL 16 clusters, Neo4j 5.x graph engine, Qdrant/Mem0 memory stores, NVIDIA Triton INT8 inference, cloud NLP evaluators, QUAD ingestion connectors, and private S3/MinIO object storage.
2. **Maha-Command Center (MCC):** Next.js 16 operator web application (`frontend/MCC`), Apache ECharts visualizations, WebAuthn FIDO2 client flows, and the *Nirdeshak* OpenUI Copilot interface.

### 3.2 Data Classification Levels
| Classification | Examples | Access & Encryption Mandate |
| :--- | :--- | :--- |
| **Restricted / Secret-Credential** | JWT signing keys, HMAC salts, FIDO2 break-glass tokens, DB/API secrets | KMS/HSM custody only; MUST NOT appear in Git, logs, or container env plaintext |
| **Official / Sensitive (Tenant-Scoped)** | Unpublished DIO drafts, `fact_checks`, raw citizen complaints, audit logs, internal telemetry | Strict 36-district RBAC + RLS; TLS 1.3/mTLS in transit; AES-256/KMS at rest |
| **Official / Internal Aggregate** | District 100-Point Index snapshots, StGNN border risk scalars | Authenticated RBAC read per tier; anonymized for CMO/Cabinet Observer dashboards |
| **Public / Published** | Approved official DGIPR press releases and verified public advisories | Published via sanitized channels after executive approval |

### 3.3 Data Residency, Vendor Attestations & Deletion Guarantees
In compliance with DPDPA 2023 and Maharashtra Government procurement rules:
1. **Permitted Sovereign Regions:**
   - **Primary Production Region:** Approved Maharashtra Government sovereign datacenter / cloud region (Pune).
   - **Approved Secondary / DR Region:** Approved sovereign secondary region (Mumbai).
   - **Backups & Logging Region:** Database backups, WAL archives, object storage replicas, and SIEM logs MUST remain strictly within approved Indian sovereign regions.
2. **Contractual & Technical Vendor Verification (No Unverified Endpoint Assumptions):**
   - Selecting an Indian API endpoint alone does NOT guarantee telemetry, traces, or metadata remain in India.
   - Before production use of any external AI or SaaS vendor, DGIPR MUST obtain: (a) executed **Data Processing Agreements (DPAs)**, (b) **zero-retention and zero-training contractual addenda**, (c) **annual subprocessor location registers**, and (d) **telemetry and log-residency attestations**.
   - Technically, citizen-identifying PII MUST be scrubbed locally before any external call, and egress proxies MUST block traffic to unapproved regions.
3. **Support Access Geography & Deletion Guarantees:** Administrative/vendor support MUST originate strictly from approved Indian government VPNs/bastions with session recording. Bulk raw tenant export outside India MUST be blocked; cryptographic erasure MUST execute upon retention expiry or verified DPDPA deletion requests.

---

## 4. Identity, Authentication, JWT Validation & Redis Revocation

### 4.1 Identity Provider (IdP) & Dynamic Roster Separation
1. **Externalized Identity Directory:** All user accounts, officer postings, division assignments, and Additional Charge (`AC`) mappings MUST be managed dynamically inside an access-controlled **Identity Provider (IdP)** (e.g., Keycloak / NIC Parichay / State IAM), NEVER hardcoded as personal names, political officeholders, or physical addresses in policy documents or Git.
2. **Standardized Principal Identifiers:** Policy and audit specs MUST reference abstract functional identifiers (e.g., `collector.mh07`, `dio.mh04`, `dd.div_pun`, `dg.state_admin`, `obs.cmo`).
3. **Directory Governance:** Live personnel-to-role mappings MUST be protected under administrative RBAC + MFA and reconciled quarterly against official transfer orders.

### 4.2 Cryptographic JWT Validation & Anti-Confusion Controls
Every incoming request to protected endpoints (`/api/v1/*`, SSE streams, WebSockets) MUST validate the bearer JWT strictly at the API Gateway / FastAPI auth middleware:

```python
# Mandatory Deployment JWT Verification Baseline (Zero Algorithm Confusion / Key Fallback)
ALLOWED_ALGORITHMS = {"RS256"}  # Asymmetric RSA-4096 ONLY in staging/production
ALLOWED_ISSUERS = {"dgipr.maharashtra.gov.in"}
ALLOWED_AUDIENCES = {"eureka-api", "mcc-command-center"}
MAX_CLOCK_SKEW_SECONDS = 30
MAX_TOKEN_LIFETIME_MINUTES = 480
IDLE_TIMEOUT_MINUTES = 60
```

The middleware MUST verify all of the following claims on **every** request:
1. **Signature & Algorithm:** Verified exclusively against the pinned IdP public JWKS (`RS256`). Symmetric `HS256` and `alg: none` MUST be rejected in staging and production; key fallback MUST NOT occur.
2. **Standard Claims:** `iss` (`in ALLOWED_ISSUERS`), `aud` (`in ALLOWED_AUDIENCES`), `exp` (not expired, skew `<= 30s`), `iat` (not in future, skew `<= 30s`), `nbf` (active), `sub` (non-empty canonical principal), and `jti` (valid UUIDv4).
3. **Typed & Normalized Domain Claims:** `role`, `district_code`, `division`, `authorized_districts`, and `delegations` MUST be parsed into strict typed schemas and normalized server-side before reaching route handlers.

### 4.3 Synchronous Redis `jti` Revocation, Cluster Quorum & Streaming Sessions
1. **Topology-Aware Revocation Writes:**
   - **Redis Sentinel Mode (Single Primary + Replicas):** Revocation writes (`revoked_token:{jti}`) MUST set `TTL >= remaining exp + MAX_CLOCK_SKEW_SECONDS` and execute `WAIT <required_replicas> <timeout_ms>` verified against the configured healthy replica count.
   - **Redis Cluster Mode (Sharded Hash Slots):** Because `WAIT` applies only to the selected shard primary/replicas and does not replace cluster-wide health verification, the service MUST verify `CLUSTER INFO cluster_state:ok` / shard quorum reachability, write `revoked_token:{jti}` with `WAIT` on the owning shard, AND increment a **monotonic backend `user_revocation_epoch`** stored in PostgreSQL/replicated state so token refreshes and re-validations reject stale epochs even across primary-replica splits.
   - Revocation writes MUST be idempotent, ordered by monotonic epoch/timestamp, and clear any local L1 auth caches.
2. **SSE & WebSocket Session Lifecycle:**
   - Initial HTTP upgrade / SSE handshake MUST complete full JWT + synchronous Redis `jti` verification prior to connection acceptance.
   - Active WebSocket and SSE streams MUST execute **periodic re-validation (`<= 60 seconds`)** AND subscribe to a revocation pub/sub channel, forcefully terminating active streams (`WS 4001` / SSE `event: auth_revoked`) when a token or user is revoked.
3. **Latency Budget, Fail-Closed Behavior & Tiered Outage Escalation:**
   - **Operational Latency Budget:** `p50 <= 2 ms`, `p95 <= 10 ms`, `p99 <= 25 ms`, with a **150 ms hard timeout** per lookup.
   - **Fail-Closed Policy:** If Redis is unreachable, in `cluster_state:fail`, experiencing primary-replica split-brain, or exceeds 150 ms, authenticated API requests and new handshakes MUST fail closed with `HTTP 503 Service Unavailable`.
   - **Tiered Escalation:** Transient failovers `< 2 minutes` MUST trigger automated Sentinel/Cluster recovery and a **P2 alert**; sustained outages `>= 5 minutes` OR affecting `>= 10%` of active operator traffic MUST escalate to **P1 CISO Incident**.

---

## 5. 36-District RBAC, PostgreSQL RLS, Neo4j Isolation & Delegation

### 5.1 Canonical 5-Tier RBAC Hierarchy
| Tier | Role Identifier | Geographic Scope | Permitted Actions | Strict Restrictions |
| :--- | :--- | :--- | :--- | :--- |
| **Tier 1A** | `DG State Admin` | Statewide (`MH-01`–`MH-36`) | Statewide read; system calibration; ingestion triggers; **dual-approved administrative score overrides (`overridden`)** | MUST NOT impersonate Collector Crisis SLA sign-offs (`REFUTED`) |
| **Tier 1B** | `CMO / Cabinet Observer` | Statewide (`MH-01`–`MH-36`) | **Strictly Read-Only** aggregate dashboards, 100-Point scores, and **PII-redacted** trend summaries | **MUST NOT** access citizen-identifying PII, raw `media_events`, unpublished drafts, or mutations |
| **Tier 2** | `Division Head` (`DIV-*`) | Constituent districts of assigned division(s) | Divisional dashboards, intra-division comparison, border contagion scalars, escalation | **MUST NOT** approve press releases or refute Collector Crisis SLA tickets |
| **Tier 3** | `District Collector` | Assigned `MH-XX` (plus active formal delegation if any) | District dashboard, press release approval, **sole Crisis SLA 90-min `REFUTED` WebAuthn sign-off**, dispute filing, read-only neighbor contagion scalars | **MUST NOT** access/mutate other districts' raw events, drafts, or scoring formulas |
| **Tier 4** | `DIO Desk` | Assigned home `MH-XX` (or explicit `authorized_districts` for AC) | Draft press releases, curate local clippings, open/tag `FactCheckTicket`, route drafts to Collector | **MUST NOT** approve releases, sign off Crisis SLA tickets, or override scores |
| **Tier 5** | `Service Principal` | Queue/table-scoped headless | QUAD ingestion, NLP scoring, Outbox CDC to Neo4j | Zero UI login; zero human-review endpoint access |

JWT role parsing accepts the operational claim aliases `Admin` / `dg_admin`, `Collector`, `DIO` / `DIO Desk`, `CMO` / `Cabinet Observer`, `Division Head`, and `Service Principal` without changing their authorization tier. `CMO` / `Cabinet Observer` remains read-only; a `Division Head` must carry a valid division claim; and a `Service Principal` is not authorized for human-facing routes. Unknown role claims are rejected rather than promoted to a broader role.

### 5.2 Canonical 36-District & 9-Division Master Topology
Every district code (`MH-01` to `MH-36`) maps deterministically to one of the 9 DGIPR divisions:
- **`DIV-MUM`:** `MH-01` (Mumbai City), `MH-02` (Mumbai Suburban)
- **`DIV-KON`:** `MH-03` (Palghar), `MH-04` (Thane), `MH-05` (Raigad), `MH-06` (Ratnagiri)
- **`DIV-PUN`:** `MH-07` (Pune), `MH-08` (Satara), `MH-09` (Solapur)
- **`DIV-KOL`:** `MH-10` (Kolhapur), `MH-11` (Sangli), `MH-12` (Sindhudurg)
- **`DIV-LAT`:** `MH-13` (Latur), `MH-14` (Dharashiv), `MH-15` (Nanded), `MH-16` (Hingoli)
- **`DIV-CSN`:** `MH-17` (Chhatrapati Sambhajinagar), `MH-18` (Jalna), `MH-19` (Parbhani), `MH-20` (Beed)
- **`DIV-NSK`:** `MH-21` (Nashik), `MH-22` (Jalgaon), `MH-23` (Dhule), `MH-24` (Nandurbar), `MH-25` (Ahilyanagar)
- **`DIV-AMT`:** `MH-26` (Amravati), `MH-27` (Buldhana), `MH-28` (Washim), `MH-29` (Yavatmal), `MH-30` (Akola)
- **`DIV-NGP`:** `MH-31` (Nagpur), `MH-32` (Wardha), `MH-33` (Bhandara), `MH-34` (Gondia), `MH-35` (Gadchiroli), `MH-36` (Chandrapur)

> **90-Minute Crisis SLA Precision Rule:** A late rebuttal signed after 90 minutes MUST still be allowed to close the ticket (`REFUTED`) to halt misinformation, **but the Crisis SLA Pillar score for that incident window MUST remain 0/20 points**.

### 5.3 Hardened PostgreSQL 16 Row-Level Security (RLS) & SQLite Ban
1. **Strict Database URL Allowlist:**
   - Embedded SQLite (`sqlite://`, `eureka.db`) MUST be rejected at **every** application startup and Alembic migration across **all** non-unit-test environments (`production`, `staging`, `qa`, `uat`, `dr`, `ci-integration`).
   - Startup and migration entrypoints MUST validate parsed URL schemes against `ALLOWED_DB_SCHEMES = {"postgresql+asyncpg", "postgresql+psycopg", "postgresql+psycopg2", "postgresql"}` and disallow unapproved hosts/drivers. Unit-test SQLite MAY run only under an explicit local harness flag compiled/disabled out of deployment containers.
2. **Complete Multi-Tenant, Multi-Role Forced PostgreSQL RLS:**
   - Separate database roles MUST be enforced: `eureka_migrator` (table owner, migrations only), `eureka_app_user` (runtime API, `NOINHERIT NOSUPERUSER NOBYPASSRLS`), and `eureka_ingest_svc` (service principal for `raw_events`/`scoring`/`outbox` only).
   - At the start of every transaction after pool checkout, the backend MUST execute transaction-local `SET LOCAL` (auto-resetting on commit/rollback; connection pools MUST also issue `RESET ALL` on return):
     - `app.role` (`DG State Admin`, `CMO Observer`, `Division Head`, `District Collector`, `DIO Desk`, `Service Principal`)
     - `app.authorized_districts` (validated comma-separated `MH-XX` list computed server-side from home district + active non-expired delegations + division constituent districts for `Division Head`)
     - `app.delegation_active` (`true`/`false`)
   - Explicit per-operation policies MUST cover `SELECT`, `INSERT`, `UPDATE`, and deny `DELETE` and unauthenticated `PUBLIC` access:

```sql
ALTER TABLE media_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE media_events FORCE ROW LEVEL SECURITY;

REVOKE ALL ON media_events FROM PUBLIC;
GRANT SELECT, INSERT, UPDATE ON media_events TO eureka_app_user;
GRANT INSERT, SELECT ON media_events TO eureka_ingest_svc;
-- DELETE is NOT granted to runtime application or service roles

-- 1. SELECT: DG State Admin statewide; Division Head / Collector / DIO restricted to server-expanded app.authorized_districts;
--    CMO Observer explicitly DENIED raw media_events (reads only anonymized aggregate views).
CREATE POLICY media_events_select_policy ON media_events
    FOR SELECT TO eureka_app_user, eureka_ingest_svc
    USING (
        nullif(current_setting('app.role', true), '') IN ('DG State Admin', 'Service Principal')
        OR (
            nullif(current_setting('app.role', true), '') IN ('Division Head', 'District Collector', 'DIO Desk')
            AND district_code = ANY(string_to_array(coalesce(current_setting('app.authorized_districts', true), ''), ','))
        )
    );

-- 2. INSERT: Restricted to DG State Admin, Collector, DIO Desk (own/authorized district), and Service Principal
CREATE POLICY media_events_insert_policy ON media_events
    FOR INSERT TO eureka_app_user, eureka_ingest_svc
    WITH CHECK (
        nullif(current_setting('app.role', true), '') IN ('DG State Admin', 'Service Principal')
        OR (
            nullif(current_setting('app.role', true), '') IN ('District Collector', 'DIO Desk')
            AND district_code = ANY(string_to_array(coalesce(current_setting('app.authorized_districts', true), ''), ','))
        )
    );

-- 3. UPDATE: Restricted strictly to DG State Admin (override workflow) or Collector/DIO within authorized districts
CREATE POLICY media_events_update_policy ON media_events
    FOR UPDATE TO eureka_app_user
    USING (
        nullif(current_setting('app.role', true), '') = 'DG State Admin'
        OR (
            nullif(current_setting('app.role', true), '') IN ('District Collector', 'DIO Desk')
            AND district_code = ANY(string_to_array(coalesce(current_setting('app.authorized_districts', true), ''), ','))
        )
    )
    WITH CHECK (
        nullif(current_setting('app.role', true), '') = 'DG State Admin'
        OR (
            nullif(current_setting('app.role', true), '') IN ('District Collector', 'DIO Desk')
            AND district_code = ANY(string_to_array(coalesce(current_setting('app.authorized_districts', true), ''), ','))
        )
    );

-- 4. DELETE: Explicitly denied across all application and service roles
CREATE POLICY media_events_deny_delete ON media_events
    FOR DELETE TO PUBLIC
    USING (false);
```
   - Forced RLS policies with identical role-specific separation MUST be deployed on `fact_checks`, `composite_scores`, `raw_events`, and `human_review_actions` (with `CMO Observer` restricted strictly to sanitized aggregate views).

### 5.4 Temporary Delegation & Multi-Charge Protocol
For District Collector Additional Charge (`GAD GR`) and concurrent DIO/Divisional postings:
1. **Explicit Non-Recursive Delegation Graph:**
   ```json
   "delegations": [
     {
       "source_district": "MH-07",
       "target_district": "MH-09",
       "gr_order_no": "GAD-GR-2026-CHG-4412",
       "valid_from": 1793347200,
       "valid_until": 1793520000,
       "max_depth": 1
     }
   ]
   ```
2. **Mandatory Checks:** Reject `max_depth != 1` (zero privilege chaining/re-delegation); validate `valid_from <= now <= valid_until` independently of JWT `exp`; require acting officer's own WebAuthn assertion (no bypass); log `(actor_sub, acting_for_district, gr_order_no, action, timestamp)` into `human_review_actions`; generate periodic delegation audit reports for DG State Admin.

### 5.5 Zero-Trust Cross-District Boundary & 3-Strike Lockout
- Unauthorized cross-district requests MUST return `HTTP 403 Forbidden` and emit SIEM alerts.
- **3-Strike Lockout:** Three (3) cross-district violations within 15 minutes MUST revoke `jti` in Redis, increment `user_revocation_epoch`, lock the account (`is_locked = TRUE`), terminate active SSE/WebSocket sessions, and notify the CISO Office.

### 5.6 Neo4j 5.x Graph Boundary Controls
- Zero general Cypher endpoint; runtime API queries MUST use a **read-only Neo4j role** while writes occur solely via the `Outbox CDC` credential.
- Only allowlisted server-side repository templates MAY execute, enforcing `max_hops <= 2`, timeout `<= 2000 ms`, result redaction, label/metadata checks, and query audit logging.
- Neighbor contagion queries (`-[:SHARES_BORDER_WITH]->`) MUST return only scalar `predicted_diffusion_risk` properties and MUST NEVER traverse neighbor `:HAS_EVENT` nodes.

---

## 6. WebAuthn (FIDO2) & Emergency Crisis Break-Glass Protocol

### 6.1 Mandatory WebAuthn Biometric Enforcement
A hardware FIDO2 / platform WebAuthn assertion (zero backend biometric storage) MUST be verified for: (1) Collector Crisis SLA `REFUTED` sign-offs, (2) Collector emergency broadcast approvals, (3) dual-approved DG State Admin `overridden` index actions, and (4) administrative account unlocks/resets.

### 6.2 Tiered Fallback & Cryptographically Bound Four-Eyes Break-Glass Protocol
1. **Step 1 — Secondary Vault Hardware Key:** Every Collector MUST register two distinct FIDO2 keys (primary carried key + secondary key stored in the Collectorate vault under Resident Deputy Collector - RDC custody). Primary key loss MUST use the secondary key first.
2. **Step 2 — Cryptographically Bound Break-Glass (Only if BOTH Keys Are Unavailable):**
   - Video confirmation is **procedural identity context only** and MUST NOT serve as a cryptographic transaction binder.
   - Requires **independent cryptographic signatures from two distinct approvers (four-eyes)**:
     - **Approver 1 (`DG State Admin`)** and **Approver 2 (`CISO` or `RDC`)**, each authenticating via hardware FIDO2 or IdP-signed approval assertion.
   - **Bound Single-Use Token (SUT) & TOTP:** The issued SUT (strictly `<= 30 min` expiry) and user-bound **TOTP** challenge (SMS OTP MUST NOT be used) MUST both be cryptographically bound (HMAC/signature) to the canonical payload:
     `SHA-256(ticket_id || target_district || action || SHA-256(intended_rebuttal_text) || approver_1_sub || approver_2_sub || authorized_at_utc || sut_nonce)`.
   - **Ticket-State Invalidation & No Auto-Approval:** The SUT MUST be immediately invalidated (atomic DB state check + Redis revocation) if the `FactCheckTicket` is closed, reopened, transferred, or superseded (`ticket_version` change), or if the 30-min / 90-min window expires. Timeout MUST NOT trigger auto-approval.
   - **Verifiable Audit Record:** `human_review_actions` MUST store the structured proof bundle (`sut_jti`, `approver_1_sub`, `approver_1_sig_hash`, `approver_2_sub`, `approver_2_sig_hash`, `totp_verified_at_utc`, `rebuttal_sha256`), revoke lost FIDO2 keys in Redis, and mandate FIDO2 re-enrollment within **24 hours**.

---

## 7. Cryptography, TLS 1.3/1.2 & Defense-in-Depth Firewall Architecture

### 7.1 Transport Layer Security (TLS) & Internal mTLS (Version-Accurate)
1. **Public Ingress Protocols & Version-Specific Cipher Suites:**
   - **TLS 1.3 (RFC 8446 — Primary Mandatory):** Approved suites ONLY: `TLS_AES_256_GCM_SHA384`, `TLS_CHACHA20_POLY1305_SHA256`, `TLS_AES_128_GCM_SHA256`. *(TLS 1.3 cipher suites MUST NOT be placed in TLS 1.2 cipher lists.)*
   - **TLS 1.2 (RFC 5246 — Legacy Gateway Fallback Only):** Approved ECDHE PFS suites ONLY: `ECDHE-ECDSA-AES256-GCM-SHA384`, `ECDHE-RSA-AES256-GCM-SHA384`, `ECDHE-ECDSA-CHACHA20-POLY1305`, `ECDHE-RSA-CHACHA20-POLY1305`, `ECDHE-ECDSA-AES128-GCM-SHA256`, `ECDHE-RSA-AES128-GCM-SHA256`.
   - **Prohibited:** SSLv2/v3, TLS 1.0, TLS 1.1, static RSA, CBC suites, 3DES, RC4, MD5. Pinned, version-specific NGINX/Envoy templates MUST be verified prior to deployment.
2. **HSTS & Certificate Lifecycle:** `Strict-Transport-Security: max-age=63072000; includeSubDomains; preload`, HTTP->HTTPS 301 redirect, OCSP stapling, Certificate Transparency logging, and automated expiry alerts (`30/14/7` days).
3. **Internal Zero-Trust mTLS Mesh:** All internal API, Celery/Redis (`rediss://`, `tls-auth-clients yes`), PostgreSQL (`sslmode=verify-full`), Neo4j (`bolt+s`), Qdrant, and Triton gRPC channels MUST enforce mutual TLS with internal PKI certificates.

### 7.2 Core Firewall Functions, Taxonomy & Operational Validation
- **Four Core Functions:** (1) **Traffic Filtering** (IP/port/protocol/state inspection); (2) **Access Control** (inter-tier policy enforcement); (3) **Malware & Attack Prevention** (payload inspection, scan/SYN-flood/exploit blocking); (4) **Logging & Monitoring** (connection telemetry to SIEM).
- **Five Firewall Layers:** Packet-Filtering (border ACLs), Stateful Inspection (`nftables`/host OS firewalls), Application-Layer Proxy (NGINX/Envoy), Next-Generation Firewall / NGFW (SDC perimeter DPI + IPS), and Web Application Firewall / WAF (OWASP Layer-7 SQLi/XSS/DDoS).
- **Mandatory Operational Controls:** Asset inventory & ACL ownership register; rule expiry & **quarterly ACL reviews**; management-plane isolation on dedicated out-of-band administrative VPN; quarterly default-deny & east-west segmentation tests; automated TLS/cipher scans (`testssl.sh`); daily IDS/IPS signature updates; encrypted firewall config backups + rollback tests; WAF false-positive review; automated IaC drift detection.

---

## 8. Secure File Uploads, Static Media & Object Storage

1. **Size, Decompression & Timeout Limits:** Max **10 MB** (images), **25 MB** (PDFs); PDFs max **100 pages**, expansion ratio `<= 10:1`, **5s parsing timeout**; images max **4096 x 4096 px**, **5s transcoding timeout**.
2. **Magic-Byte Allowlist:** Ignore client `Content-Type`; `libmagic` inspection MUST allow only `application/pdf`, `image/png`, `image/jpeg`, `image/webp` (block executables, scripts, archives, `image/svg+xml`).
3. **Fail-Closed Scanning & Quarantine:** Stream to private S3/MinIO `quarantine/...` (zero local disk temp exposure; multipart uploads auto-aborted after 1h). Inline ClamAV/sandbox (`<= 4h` signature freshness) MUST return `CLEAN` before promotion; scan failures/timeouts MUST fail closed. Infected files stay quarantined, trigger P2 SIEM alerts, and undergo sandbox disposal.
4. **Sanitization & Authorization-Bound Pre-Signed URLs:** Flatten PDFs (strip JS/XFA/launch actions); re-encode images (strip EXIF/GPS). Enforce private bucket ACLs + SSE-KMS; re-verify user district authorization on **every** pre-signed URL issuance (`TTL <= 15 min`), bound to `(principal_sub, district_code)` with `Content-Disposition: attachment`, `X-Content-Type-Options: nosniff`, and `Content-Security-Policy: default-src 'none'; sandbox`.

---

## 9. Secure Development, Container Runtime & Supply Chain

1. **Image Signing, Provenance & Vulnerability Thresholds:**
   - Pull production images solely from a private sovereign registry pinned by **SHA-256 digest** (`@sha256:...`).
   - **Cosign Verification:** CI/CD and admission controllers MUST verify image signatures against: pinned KMS/OIDC signer identity (`--certificate-identity`), trusted OIDC issuer (`--certificate-oidc-issuer`), **Rekor transparency-log inclusion proof**, and **SLSA build provenance attestation** (`cosign verify-attestation`).
   - **CVE Methodology & SLAs (CVSS v3.1/v4.0 + NVD/OSV + CISA KEV):**
     - `Critical (CVSS >= 9.0)` or **CISA KEV actively exploited**: **0 permitted** (blocks deploy; hotfix `<= 48h`).
     - `High (CVSS 7.0–8.9)`: **0 unpatched** unless covered by a formal CISO-signed exception (`<= 14-day` remediation deadline + documented compensating controls).
   - Enforce `uv.lock` / `package-lock.json` and generate **SPDX/CycloneDX SBOMs** per release.
2. **Runtime Baseline:** Non-root `USER appuser` (UID 1000), `readOnlyRootFilesystem: true`, `allowPrivilegeEscalation: false`, `capabilities.drop: ["ALL"]`, seccomp/AppArmor/SELinux, Kubernetes **Restricted** Pod Security Standards, health/readiness probes, and Vault/KMS secret injection rotated every `<= 90 days` (no secrets in env vars/images).

---

## 10. Data Protection, Scoring Integrity & AI/LLM Security (*Nirdeshak*)

1. **DPDPA Privacy:** Pseudonymize user keys in Mem0/Qdrant via `HMAC-SHA256(K_salt, username)[0:32]`; scrub PII via regex + NER before vector indexing or external LLM calls.
2. **Deterministic AI Gate & Vector Isolation:** System prompts MUST NOT enforce security. Every LLM tool call MUST pass a deterministic server gate validating `(principal, role, target_district, authorized_districts, tool_permission, output_grounding)`. Qdrant collections MUST partition/filter by `district_code` *before* similarity scoring; model/prompt versions MUST be pinned and audit-logged; enforce toxicity checks, AST allowlists, `±0.05` numerical grounding, and per-user Model DoS rate/token caps.
3. **Scoring & Data Integrity:** Cryptographically signed scoring configuration & immutable formula version per snapshot; SHA-256 `raw_events` fingerprinting; chronological lock rejecting $T_{\text{published}} < T_{\text{event}}$ (`HTTP 400`); deterministic recalculation; dual-approved overrides logged with evidence hashes in `human_review_actions`; formal Collector dispute appeal workflow.

---

## 11. Logging, Incident Response & CERT-In Compliance

1. **Tamper-Evident Logging & Timekeeping:** Target NTP sync against **NPL / NIC standard time** within `<= 100 ms` operational drift (continuously monitored with drift alerts `> 100 ms`). Ship logs to **WORM / immutable SIEM storage** with HMAC/Merkle hash-chaining for **180 days minimum** (+ automatic **Legal Hold** for active investigations).
2. **Incident Severity & CERT-In Reporting:**
   - **P1 (Critical):** Confirmed breach, RBAC/RLS bypass, credential compromise, ransomware -> Internal triage `<= 15 min`; DG/Board notice `<= 1 hour`.
   - **P2 (High):** Malware upload, persistent probing, Redis failover -> Escalation `<= 1 hour`.
   - **P3/P4 (Medium/Low):** Policy anomalies/drift -> Triaged `<= 24 hours`.
   - **Materiality & Statutory Notification:** Technical confirmation and materiality assessment rest with the **CISO**; formal statutory notification to **CERT-In** (targeting within **6 hours** of confirming a reportable incident under Section 70B Directions) and **DPBI** (under DPDPA) is executed jointly by the **CISO and DGIPR Legal / Director General**.
   - **Forensic Chain of Custody:** Capture SHA-256 hashes of memory/snapshots/logs prior to remediation.

---

## 12. Availability, Backup, Disaster Recovery & Capacity Targets

| Metric / Asset | Target / Operational Requirement |
| :--- | :--- |
| **Public & MCC Availability Target** | **`>= 99.9%`** monthly uptime (excluding approved maintenance windows `01:00–04:00 IST`) |
| **PostgreSQL 16 RPO / RTO** | Clean single-node failover via synchronous standby targets `RPO ~ 0`. Disaster recovery across network partitions or WAL corruption targets **`RPO <= 15 minutes`** and **`RTO <= 60 minutes`** (tightening to `5m / 30m` only once automated end-to-end PITR restore drills pass verification) |
| **Neo4j 5.x & Qdrant Backups** | Daily encrypted full + hourly incremental snapshots replicated across sovereign regions (Pune <-> Mumbai); **`RPO <= 1 hour`**, **`RTO <= 60 minutes`** |
| **Object Storage (S3/MinIO)** | Versioning + WORM Object Lock; cross-region encrypted replication; malware-scan evidence retained `>= 180 days` |
| **Restore Verification & Custody** | KMS separation of backup keys from DBAs; **quarterly automated end-to-end restore drills** (verifying schema, forced RLS policies, and data checksums) signed off by CISO/DBA |
| **Degraded Modes & Capacity** | Redis down -> fail-closed `503`; Postgres primary down -> synchronous standby promotion; Neo4j down -> core scoring continues while Outbox buffers graph sync; Triton/LLM down -> deterministic tabular fallback. Load-tested to **3x peak statewide concurrency** |

---

## 13. Security Testing, Control Exceptions & Policy Governance

1. **Mandatory Verification Cadence:** Automated SAST/SCA/secret/container checks on every PR; pre-release penetration testing and RBAC privilege audits; quarterly firewall, TLS, and DR restore drills.
2. **Waiver & Exception Management:** Formal justification + risk assessment + compensating controls approved jointly by **CISO and Executive Board**, tracked in an immutable Waiver Register, capped at **6 months** maximum validity, and reported annually.

---

## 14. Control-to-Evidence Matrix (Audited Against Repository State)

The statuses below reflect **direct inspection of repository files and CI workflows** as of December 2026:

| Control ID | Control Domain | Policy Ref | Repository Artifact / Observed Gap | Verification Test / Gate Identifier | Audited Status |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **CTRL-01** | JWT `RS256` & Strict Claims (`iss`/`aud`/`nbf`) | §4.2 | `backend/src/eureka/core/config.py` defaults `JWT_ALGORITHM="HS256"`; `main.py` exposes dev `/api/v1/auth/token`; `auth.py` checks `sub`/`role`/`exp` only | `backend/tests/test_api_endpoints.py` (tests dev `HS256` token only); `RS256`/negative claim tests **`REQUIRED BEFORE PROD`** | **Gap Identified (`REQUIRED BEFORE PROD`)** |
| **CTRL-02** | Synchronous Redis `jti` Revocation & Fail-Closed `503` | §4.3 | No `revoked_token` middleware, `WAIT`/epoch check, or SSE/WS revocation handler exists in `backend/src/` | `TEST-REDIS-FAILCLOSED-01` & `TEST-REDIS-PARTITION-01` | **Not Implemented (`REQUIRED BEFORE PROD`)** |
| **CTRL-03** | 36-District RBAC & Cross-District Negative Checks | §5.1, §5.5 | `verify_district_collector_scope` in `auth.py`, `conclusions.py`, `foundation_router.py`, `copilot/tools.py` | `backend/tests/test_copilot.py` & `test_phase2_security_correctness.py` (expand to all 36 districts & all endpoints) | **Partial (Code + Tests Present; Expand)** |
| **CTRL-04** | PostgreSQL 16 Forced RLS & Role Separation | §5.3 | No `ROW LEVEL SECURITY` / `FORCE ROW LEVEL SECURITY` in `docker/init_postgres.sql` or `backend/src/` | `TEST-PG-RLS-01` (negative cross-tenant `SELECT`/`INSERT`/`UPDATE`/`DELETE` + `NOBYPASSRLS`) | **Not Implemented (`REQUIRED BEFORE PROD`)** |
| **CTRL-05** | SQLite Prohibition & DB URL Allowlist | §5.3 | `config.py` builds Postgres URLs, but no explicit startup/Alembic `ALLOWED_DB_SCHEMES` rejection gate exists | `TEST-DB-ALLOWLIST-01` | **Not Implemented (`REQUIRED BEFORE PROD`)** |
| **CTRL-06** | Delegation Graph & Anti-Chaining Validation | §5.4 | No delegation object validator or `max_depth=1` enforcement exists in `auth.py` | `TEST-DELEGATION-01` | **Not Implemented (`REQUIRED BEFORE PROD`)** |
| **CTRL-07** | 3-Strike Cross-District Lockout | §5.5 | No violation counter or auto-lockout middleware exists in `backend/src/` | `TEST-RBAC-3STRIKE-01` | **Not Implemented (`REQUIRED BEFORE PROD`)** |
| **CTRL-08** | Neo4j Read-Only Role, Depth Limit & Isolation | §5.6 | Cypher batching & Outbox code present; no read-only role split or `max_hops <= 2` query cap test observed | `backend/tests/test_neo4j_tasks.py`, `test_outbox_worker.py` + `TEST-NEO4J-ISOLATION-01` (**`REQUIRED BEFORE PROD`**) | **Partial (Needs Isolation Enforcement & Tests)** |
| **CTRL-09** | WebAuthn FIDO2 & Bound Break-Glass Recovery | §6.1, §6.2 | `webauthn_router.py` present; four-eyes cryptographic Break-Glass SUT & TOTP binding not yet implemented | `backend/tests/test_webauthn.py` + `TEST-BREAKGLASS-E2E-01` (**`REQUIRED BEFORE PROD`**) | **Partial (WebAuthn Present; Break-Glass Missing)** |
| **CTRL-10** | TLS 1.3/1.2, Version-Specific Ciphers, HSTS & mTLS | §7.1 | `deploy/nginx/savi-vps.conf` currently listens on HTTP port `80` with `Access-Control-Allow-Origin: *` and no TLS 1.3/mTLS config | `GATE-TLS-SCAN-01` (`testssl.sh` + mTLS verification) | **Gap Identified (`REQUIRED BEFORE PROD`)** |
| **CTRL-11** | Firewall Default-Deny, WAF & East-West Isolation | §7.2, §7.3 | No firewall/WAF IaC definitions or east-west segmentation probes exist in repo | `GATE-FW-SEGMENT-01` | **Not Verified in Repo (`REQUIRED BEFORE PROD`)** |
| **CTRL-12** | Secure File Upload, Antivirus & Pre-Signed URLs | §8 | No `libmagic`/ClamAV/quarantine/S3 pre-signed upload pipeline exists in `backend/src/` | `TEST-UPLOAD-PIPELINE-01` | **Not Implemented (`REQUIRED BEFORE PROD`)** |
| **CTRL-13** | Signed Containers, Digest Pinning & Runtime Hardening | §9 | Root `Dockerfile` lacks non-root `USER`, read-only FS, digest pinning, and Cosign/Trivy/SBOM CI checks | `GATE-CONTAINER-SEC-01` | **Gap Identified (`REQUIRED BEFORE PROD`)** |
| **CTRL-14** | AI Copilot Deterministic Gate & Vector Isolation | §10.2 | `copilot/tools.py` & `openui_generator.py` implement key isolation, 10 tools, RBAC checks, AST grounding; Qdrant per-district vector filter tests absent | `backend/tests/test_copilot.py`, `test_phase2_security_correctness.py` + `TEST-RAG-ISOLATION-01` (**`REQUIRED BEFORE PROD`**) | **Partial (Tool/AST Tests Present; Vector Isolation Needed)** |
| **CTRL-15** | Scoring Integrity, Fingerprinting & Chronological Lock | §10.3 | `scoring_engine.py`, `raw_events` tests present; signed formula config & dual-approval override workflow not yet verified | `backend/tests/test_scoring_engine.py`, `test_benchmark_scores.py`, `test_phase3_data_truth.py` | **Partial (Engine Tests Present; Signed Overrides Needed)** |
| **CTRL-16** | Frontend URL Sanitization & Auth Redirect Hardening | §3.1, §10 | `frontend/MCC/src/lib/urlSecurity.ts` & redirect checks present | `frontend/MCC/tests/url_security.test.mjs`, `auth_redirect.test.mjs` (invoked by `frontend-ci.yml`) | **Implemented in Repo (Tests Present)** |
| **CTRL-17** | 180-Day WORM SIEM Logging & NTP Drift Alerts | §11 | No WORM SIEM shipper or NTP monitoring manifests in repo | `GATE-SIEM-WORM-01` | **Not Verified in Repo (`REQUIRED BEFORE PROD`)** |
| **CTRL-18** | Backup, Cross-Region DR & Restore Drills | §12 | No automated PITR restore drill scripts or backup verification logs in repo | `GATE-DR-RESTORE-01` | **Not Verified in Repo (`REQUIRED BEFORE PROD`)** |
| **CTRL-19** | CI/CD Security & Test Workflows | §13.1 | `eureka-ci.yml` runs only `test_api_endpoints.py`; `postgres-ci.yml` & `frontend-ci.yml` present; SAST/SCA/Trivy/Cosign gates absent | GitHub Actions (`eureka-ci.yml`, `postgres-ci.yml`, `frontend-ci.yml`) | **Partial (CI Present; Security Gates Missing)** |

---

## 15. Document Control & Sign-Off

| Version | Date | Description | Author | Approver |
| :--- | :--- | :--- | :--- | :--- |
| **1.0.0–2.4.0** | 2026-10-26 to 2026-12-02 | Baseline policy, 36-District RBAC, Collector governance, TLS/Firewall, Hardening Addendum, and Governance Roster mapping | Lead Security Architect & Engineering Team | Director General, DGIPR |
| **3.0.0** | 2026-12-02 | Initial Audit Remediation Release (RFC 2119 language, IdP principal separation, forced RLS, Redis quorum, bound Break-Glass, supply chain, and Control-to-Evidence Matrix) | Lead Security Architect & Audit Remediation Team | Director General & Chief Secretary, DGIPR / CISO |
| **3.1.0** | 2026-12-02 | **Second-Pass Audit & Repo-Evidence Reconciliation:** Added Division Head/Service/CMO exclusion in PostgreSQL RLS, Redis Cluster vs. Sentinel `WAIT`/epoch split-brain semantics + SSE/WS re-validation + tiered outage escalation, cryptographic four-eyes Break-Glass proof + ticket-state SUT invalidation, strict TLS 1.2 vs. 1.3 cipher separation, realistic PostgreSQL RPO/RTO targets, CVSS/KEV/Cosign Rekor+SLSA definitions, verifiable vendor residency attestations, CERT-In materiality wording, sanitized public `SECURITY.md`, and updated `CTRL-01`–`CTRL-19` statuses strictly against observed repository files | Lead Security Architect & Audit Remediation Team | Director General & Chief Secretary, DGIPR / CISO / Executive Board |
