# Project EUREKA — Phase 4D.3.1: Backend Correctness, Feature Alignment & Verification Closure

**Status:** `COMPLETE WITHIN APPROVED SCOPE`\
**Branch:** `feature/newspaper-ingestion-ocr`\
**HEAD:** `0d576ab0a798ee76f2dfcdec71c1c239f3fb9efb`\
**Migration `007_newspaper_foundation.py` SHA-256:** `e2ff28a80d5adf613a459e0085de73e52c2b2dfa8f857cc90c80d2b8dfc51829` (preserved byte-exact)\
**Date:** 2026-12-20\

---

## 1. Feature Traceability Matrix

| Req ID | User Requirement | Backend Implementation | Input | Expected Output | Existing Test | Actual Evidence | Frontend Dependency | Status | Remaining Gap |
|---|---|---|---|---|---|---|---|---|---|
| R01 | List publications | `NewspaperReadService.list_publications` (`api_service.py`) | Principal | `list[NewspaperPublicationDTO]` | `test_l2_all_user_scenarios_end_to_end` | 4 synthetic pubs (`lokmat`, `loksatta`, `maharashtratimes`, `sakal`) verified | Map UI IDs cleanly (alias table below) | `VERIFIED` | FastAPI route deferred to Phase 4E |
| R02 | Select edition & date | `list_editions`, `get_edition_detail` | `pub`, `edition_code`, date range, principal | District-scoped edition summaries | `test_l2_all_user_scenarios_end_to_end` | Multi-date & multi-region isolation verified | Date picker & edition selector | `VERIFIED` | FastAPI route deferred |
| R03 | Dynamic page tabs (numeric order) | `list_edition_pages` (`ORDER BY page_number ASC`) | `edition_id`, `limit`, `offset` | Ordered `1..12` `NewspaperPageMetadataDTO` | `test_l2_all_user_scenarios_end_to_end` | Exact `1..12` numeric order verified (not lexical) | Replace static mock tabs | `VERIFIED` | Printed page number optional metadata only |
| R04 | Select any page (incl. p.10) | `get_page_metadata`, `authorize_page_access` | `edition_id`, `page_id` | Matching page DTO; cross-edition `403` | `test_l2_all_user_scenarios_end_to_end` | Page 10 returned exact p.10 image/text; mismatch denied | URL/state binding | `VERIFIED` | — |
| R05 | Static rendered page image | `get_page_image` + `parse_png_dimensions` | `edition_id`, `page_id` | PNG bytes + `image_width_px`, `image_height_px`, SHA-256 | `test_l2_all_user_scenarios_end_to_end` | Returns PNG + dimensions `1x1` / `300 DPI` assets verified | `<img src="/api/...">` proxy | `VERIFIED` | FastAPI binary route deferred |
| R06 | OCR text retrieval | `get_page_text` | `edition_id`, `page_id`, `include_mock` | NFC text + provenance (`is_mock`, `accuracy_verified=false`) | `test_l2_all_user_scenarios_end_to_end` | Available/unavailable/mock gating verified | Side-pane OCR panel | `VERIFIED` | GT accuracy `0/24 VERIFIED` |
| R07 | Marathi/English/mixed search | `search_newspaper_pages`, `search_content` | `NewspaperSearchRequestDTO` | Ranked exact→fuzzy hits, `has_more`, snippets | `test_l2_pg16_exact_first_pagination_...` | `15+5`, `20`, `5`, `0` matches SQL reference 1:1 | Search UI + pagination | `VERIFIED` | Broad 35KB typo queries `~11s` on 1,680p laptop |
| R08 | Navigate hit → exact page | `NewspaperSearchHitDTO` | Hit IDs | `publication_code`, `edition_id`, `publish_date`, `page_id`, `physical_page_number` | `test_l2_all_user_scenarios_end_to_end` | Round-trip search hit → p.10 verified | Router jump handler | `VERIFIED` | — |
| R09 | Image accessible independently of OCR | `rendering.py` + `get_page_image` | `FAILED` page w/ PNG | Image `200`, text unavailable | `test_l2_all_user_scenarios_end_to_end` | Survived simulated OCR failure & crash | Separate image/text UI states | `VERIFIED` | — |
| R10 | Authorized edition upload | `upload_edition` → `DirectUploadAdapter` → `AcquisitionService` | `NewspaperUploadRequestDTO` | `202`/accepted DTO, dup idempotent, conflict `409` | `test_l1_api_service_contracts_...` | Admin allowed, district denied, dup/409 verified | Upload form (admin) | `VERIFIED` | District write policy pending approval |
| R11 | Optional outbound SFTP pull | `sftp_adapter.py` (`ParamikoSFTPTransport`, simulator) | `SFTPConnectionConfig`, manifest/filename | Shared `EditionBundle` & dedup | `test_l2_all_user_scenarios_end_to_end`, `phase4d1_sftp_live` | Parity w/ direct upload + live Paramiko 4.0.0 loopback | None (backend job) | `IMPLEMENTED_PARTIALLY_VERIFIED` | Real publisher/DGIPR feed & OpenSSH `sshd` |
| R12 | Recover failed page w/o edition rerun | `retry_failed_page` → `rerun_failed_page` | `edition_id`, `page_id` | `RETRY_ELIGIBLE`, PNG preserved, siblings intact | `test_l2_pg16_crash_after_render_...` | Verified on PG16 + live isolated Redis `6389` | Retry button (admin) | `VERIFIED` | Real worker SIGKILL test not executed in 4D.3.1 |
| R13 | Manual rectangular clipping | Future MCC UI + `image_width_px`/`height_px`/SHA-256 | Rendered image | Original-resolution coordinates & source attribution | `test_l2_all_user_scenarios_end_to_end` | Dimensions & checksum exposed on payload | Canvas/crop UI | `INTENTIONALLY_DEFERRED` | Phase 5 UI/clipping workflow |
| R14 | Native PDF text usability gate | `pdf_text.py` (`evaluate_native_text_usability`) | PDF bytes | `PDF_TEXT` only if clean; else OCR | `test_l2_all_user_scenarios_end_to_end`, `phase4b` | Clean text accepted; header-only hybrid rejected | None | `VERIFIED` | — |
| R15 | Engine independence & future external OCR | `BaseOCREngine`, `paddle_gpu.py`, `document_ai.py` | `PageProcessingRequest` | Normalized `OCRPageResult` | `phase4d_paddle_ocr`, Kaggle 4D.2 | Live Kaggle `14/14` verified; DocAI fail-closed | None | `EXTERNAL_DEPENDENCY` | DocAI needs GCP; formal engine selection open |

---

## 2. District-to-Edition Mapping Verification (`authorization.py`)

Reuses EUREKA's authoritative 36-district registry (`eureka.core.reference_data.DISTRICTS` & `DISTRICT_ALIASES`) **read-only** — zero duplicate district registries created.

**Critical defects found & fixed in Phase 4D.3.1:**
1. Previously raw string comparison locked out every real `TokenData(district_code="MH-01")` from `edition_code="mumbai-city"`.
2. Previously `first_seg = ed_norm.split("-", 1)[0]` conflated `mumbai-suburban` (`MH-02`) with `mumbai-city` (`MH-01`).
3. During implementation, an empty-token bug was caught by test: `_normalize_scope_token("मुंबई")` produced `""` which mapped to the last alias (`MH-30`, Akola) — fixed with strict non-empty guards before dict insertion and lookup.

| Input / Principal | Edition / Metadata | Canonical Resolution | Allowed? | Verified |
|---|---|---|---|---|
| `DG State Admin` (`None`) | Any / `statewide-special` | State-wide bypass | **ALLOW** | Yes |
| `District Collector` (`MH-01`) | `mumbai-city` (no metadata) | `MH-01 == MH-01` | **ALLOW** | Yes |
| `District Collector` (`MH-01`) | `mumbai-suburban` (no metadata) | `MH-01 != MH-02` | **DENY** | Yes |
| `District Collector` (`MH-02`) | `mumbai-suburban` | `MH-02 == MH-02` | **ALLOW** | Yes |
| `District Collector` (`MH-07`) | `pune-city` / `mumbai-city` w/ `metadata.district_code="MH-07"` | `MH-07 == MH-07` | **ALLOW** | Yes |
| `District Collector` (`MH-01`) | `mumbai-city` w/ `metadata.district_code="MH-07"` | Explicit meta overrides code | **DENY** | Yes |
| `District Collector` (`MH-99`) | `mumbai-city` | Unknown (`None`) | **DENY** | Yes |
| `DIO Desk` (`None`) | `mumbai-city` | Missing (`None`) | **DENY** | Yes |
| Any district role | `"अज्ञात जिल्हा"` / `statewide-special` | Unknown (`None`) | **DENY** | Yes |

*Note: Multi-district edition access rules and whether Collectors/DIOs may read statewide editions remain pending DGIPR business approval.*

---

## 3. Search Correctness & Pagination Closure (PG16 `5433`)

**Defect found & fixed:** `api_service.py`'s `search_content()` previously fetched `fetch_limit = min(200, max(req.limit + req.offset, req.limit * 4))` and filtered districts *after* SQL `LIMIT`, silently truncating valid in-scope hits behind higher-ranked out-of-scope editions. Now `allowed_edition_ids` is resolved first and pushed **into SQL** for both Stage 1 (exact) and Stage 2 (fuzzy) *before* `LIMIT`/`OFFSET`, plus `has_more` is computed via `limit + 1`.

**15 Exact + 30 Fuzzy (+ 5 control rows + 25 newer out-of-scope `MH-07` exact hits), Page Size `20`:**
- Page 1 (`offset=0`): `20` hits (`15` exact + `5` fuzzy), `has_more=True`.
- Page 2 (`offset=20`): `20` hits (all fuzzy), `has_more=True`.
- Page 3 (`offset=40`): `5` hits (all fuzzy), `has_more=False`.
- Page 4 (`offset=60`): `0` hits, `has_more=False`.
- Union: `45` unique IDs (`0` duplicates, `0` omissions), **identical order and membership** to an independent single-SQL reference query (`CASE WHEN ILIKE ... THEN 1 ELSE 0 END DESC, word_similarity DESC, publish_date DESC, page_number ASC, id ASC`).
- Admin query: all `70` hits (`25` Pune + `15` Mumbai exact + `30` Mumbai fuzzy) returned intact.

---

## 4. Realistic Marathi Search Performance (`35.5 KB` UTF-8/Page, PG16 `5433`)

Matches Phase 4D.2 measured real *Lokmat* broadsheet average (`36.7 KB/page` UTF-8), bounded with `statement_timeout = 15s`, sequential execution, 1 cold + 3 warm runs per query:

| Metric / Query | Stage A: `392` pages (`avg=35,486 B`, `7.9 MB` total) | Stage B: `1,680` pages (`avg=35,453 B`, `20 MB` total) |
|---|---:|---:|
| Table heap / `trgm` GIN index | `128 kB` / `4,528 kB` | `472 kB` / `6,744 kB` |
| `common_mumbai` (exact) | `135.2 ms` (cold `134.8`) | `544.7 ms` (cold `601.9`) |
| `common_maharashtra` (exact) | `133.3 ms` | `527.8 ms` |
| `exact_mahanagarpalika` | `136.4 ms` | `524.7 ms` |
| `exact_prasiddha` | `204.2 ms` | `522.3 ms` |
| `mixed_dgipr_mumbai` (exact hits) | `139.7 ms` | `551.3 ms` |
| `dev_numeral` (`२०२६`) / `asc_numeral` (`2026`) | `141.2 ms` / `127.8 ms` | `505.4 ms` / `493.3 ms` |
| `scoped_mh01_mumbai` (exact) | `170.4 ms` | `511.7 ms` |
| `rare_term` / `no_match` | `1,277.9 ms` / `1,497.5 ms` | `4,958.4 ms` / `5,694.9 ms` |
| `typo_mahanagarpalaka` (0 exact → fuzzy) | `2,701.2 ms` | **`10,917.2 ms`** |
| `typo_prasidva` (0 exact → fuzzy) | `2,561.2 ms` | **`11,032.7 ms`** |
| `mixed_marathi_eng` (0 exact → fuzzy) | `2,490.0 ms` | **`10,959.3 ms`** |
| `scoped_mh01_typo` (fuzzy, `MH-01`) | `1,903.4 ms` | **`6,839.2 ms`** |

- **Stage C (`5,040` pages × `35.5 KB`):** Deliberately **skipped** to protect laptop stability (linear scaling projects `~33s` on broad fuzzy queries, exceeding `statement_timeout=15s`).
- **Architectural implication for Phase 4E/5:** Default future search endpoints to **date-windowed** queries (e.g., last 7–30 days) and consider `fuzzy=false` as the UI default with an explicit opt-in fuzzy toggle. No extra search engine, extension, or migration introduced.

---

## 5. Frontend Integration Readiness Matrix (Read-Only Audit)

Inspected `frontend/MCC/src/components/portal/NewspaperScreen.tsx`, `newspaperClippingsData.ts`, and `backendClient.ts` (zero frontend files modified).

| Frontend Action | Current Mock Field | Backend Service Method | Backend Field | Type / Transform | Missing / Risk | Resolution |
|---|---|---|---|---|---|---|
| Publication selector | `id`: `'loksatta'`, `'sakal'`, `'maharashtratimes'`, `'lokmat'` | `list_publications` | `code`, `display_name` | Map aliases (`lokmat_marathi`↔`lokmat`, `maharashtra_times`↔`maharashtratimes`) explicitly in Phase 4E/5 | **Risk:** Benchmark vs UI slug mismatch | Keep DB codes intact; add explicit adapter map in API/UI boundary |
| Edition / district selector | `editionName`, `district` | `list_editions` | `edition_code`, `publish_date`, `regional_variant` | Match `TokenData.district_code` (`MH-01..MH-36`) | No `edition_name_mr` field yet | Format display label from `reference_data` in Phase 5 |
| Date switcher | `dateStr` (display string) | `list_editions(date_from, date_to)` | `publish_date` (`ISO date`) | Format Marathi/English locale client-side | UI currently lacks `<input type="date">` | Add date picker in Phase 5 |
| Dynamic page tabs | `pages[].pageNumber` | `list_edition_pages` | `physical_page_number`, `printed_page_number` | Ordered `1..N` numerically | `printed_page_number` null unless metadata supplied | Show physical page tab; show printed label only when present |
| Static page image | HTML mock layout | `get_page_image` | Binary + `image_width_px`, `image_height_px`, `sha256` | Fetch via authenticated Next.js proxy | No public static URL (intentional) | Proxy via `/api/newspaper/...` with Bearer token |
| OCR transcript panel | `ocrTextMr` | `get_page_text` | `ocr_text`, `is_mock`, `accuracy_verified=false` | Render NFC text; hide mock for non-admins | `ocrTextEn` translation absent (no mandatory LLM) | Show single canonical text + extraction provenance |
| Search & jump | Client `.toLowerCase().includes` | `search_content` | `hits[]`, `has_more`, `snippet`, `physical_page_number` | Jump to `(edition_id, page_id)` | Broad fuzzy latency on 30d+ unwindowed corpus | Pass `date_from`/`date_to` + `fuzzy` toggle |
| Loading/error/empty | None (static) | `NewspaperServiceError` | `error_code`, `http_status`, sanitized `message` | Distinguish `401/403/404/409/500/503` | — | Wire UI banners cleanly in Phase 5 |

---

## 6. Manual Clipping Compatibility (Future Phase 5)

No clipping endpoints/UI implemented. Verified backend readiness:
- Stable `page_id`, `edition_id`, `physical_page_number`, optional `printed_page_number`, `image_sha256`, **pure-Python `image_width_px` & `image_height_px`** (added to `NewspaperPageImagePayloadDTO` via `parse_png_dimensions()`), OCR-independent retrieval, and source attribution.
- **Coordinate mapping for client-side cropping:** Given displayed image bounding box `(dx, dy, dw, dh)` excluding letterbox offsets, zoom `z`, and original pixel dimensions `(W, H)`:
  `x_orig = ((x_screen - offset_x) / dw) * W`, `y_orig = ((y_screen - offset_y) / dh) * H` (same scale for width/height), clamped to `[0, W]` × `[0, H]`. Initial V1 manual clipping can run fully client-side against the authenticated original-resolution image without adding server-side crop dependencies.

---

## 7. Storage & Worker Safeguards

- **PNG/JPEG/TIFF validation (`validators.py`):** Extended `_validate_image_magic()` with PNG `IHDR` dimension bounds (`1..12000 px`, `<= 100M px`), PNG `IEND` trailer check, and JPEG `EOI` (`\xff\xd9`) truncation check (zero Pillow dependency in core API venv).
- **Storage exhaustion / symlinks / orphans:** Verified in `test_newspaper_phase4d3_hardening.py` (`ENOSPC` sanitized, symlink components rejected, read-only `inspect_storage_usage()`, atomic writes, rollback cleanup).
- **Worker exclusivity:** `ENVIRONMENT=production` + `NEWSPAPER_PIPELINE_ENABLED=true` + `mock` fails closed in both `tasks.py` and `Dockerfile.newspaper-worker` `ENTRYPOINT`. Compose profiles alone cannot stop launching both profiles simultaneously; orchestration must enforce one active worker mode per queue.
- **Live vs simulated interruption:** PG16 crash-after-render + expired claim recovery + stale write rejection + **live isolated Redis `6389` non-eager dispatch/consume** verified. Actual Celery worker OS `SIGKILL` test was **not** executed in Phase 4D.3.1 (containerized `-c 2` live worker was verified in Phase 4D.1).

---

## 8. Troubleshooting Table

| Symptom | Possible Layer | Safe Diagnostic Evidence | Expected Recovery | Relevant Module / Test |
|---|---|---|---|---|
| Publication list empty | Feature flag / DB seed | `503 FEATURE_DISABLED` or `0` active rows | Enable flag in env or register edition | `repositories.py`, `api_service.py` |
| Wrong edition / `403` for officer | District mapping (`MH-XX`) | `edition_code` vs `TokenData.district_code` | Verify canonical `MH-01..MH-36` or `metadata.district_code` | `authorization.py`, `test_l1_canonical_district_...` |
| Page image unavailable | Render step / storage | `image_available=false` or `ASSET_UNAVAILABLE` | Check render task logs; rerun page | `rendering.py`, `storage.py` |
| OCR remains `PENDING`/`PROCESSING` | Worker / outbox / lease | `get_processing_status()` counts + `lease_expires_at` | Verify single worker on `-Q newspaper_ocr`; recovery sweep | `processing.py`, `tasks.py` |
| Search returns no hits | Status / mock / district / NFC | `is_mock`, `status`, `allowed_edition_ids` | Ensure `COMPLETED`, non-`MOCK`, valid district & date | `repositories.py`, `test_l2_pg16_exact_first_...` |
| Search slow (`>5s`) | Broad fuzzy on 35KB pages | `fuzzy=true` with no date filter | Add `date_from`/`date_to` or set `fuzzy=false` | `bench_realistic_marathi_4d31.py` |
| Retry unavailable (`409`) | Page state | `page_status` not in `FAILED`/`RETRY_ELIGIBLE` | Wait for active lease or inspect completed state | `api_service.py`, `processing.py` |
| Worker fails at startup | Role/engine mismatch | `WORKER_MOCK_FORBIDDEN_IN_PRODUCTION` / `WORKER_ROLE_ENGINE_MISMATCH` | Match `NEWSPAPER_WORKER_ROLE` & `NEWSPAPER_OCR_ENGINE` | `tasks.py`, `Dockerfile.newspaper-worker` |
| Storage write failure | Disk space / perms | `StorageSpaceExhaustedError` (`ENOSPC`) | Free volume space; retry failed page | `storage.py` |

---

## 9. Four-Level Test Results (Reconciled, Separate Runs)

| Run | Command / Environment | Collected | Passed | Failed | Skipped | Deselected | Time / Exit |
|---|---|---:|---:|---:|---:|---:|---|
| **Closure suite (`4d31`)** | `pytest tests\test_newspaper_phase4d31_closure.py -v` (`PG16:5433`) | `4` | **`4`** | `0` | `0` | `0` | `3.06s` / `RC=0` |
| **Consolidated 20-file L4 (`task-828`)** | 14 Newspaper + 6 neighboring files (`PG16:5433`, `Redis:6389`, `EUREKA_TEST_DB_URL` set) | `225` | `219` | `2` | `4` | `0` | `218.69s` / `RC=1` |
| **Post-fix rerun (`task-835`)** | `test_newspaper_phase4d3_hardening.py` + `test_newspaper_phase4d_integration.py` (`PG16:5433`, `Redis:6389`, `EUREKA_TEST_REDIS_URL` set) | `21` | **`21`** | `0` | `0` | `0` | `13.05s` / `RC=0` |

- `task-828` reconciliation: `219 + 2 + 4 + 0 = 225`. Both failures were solely `test_newspaper_phase4d3_hardening.py:79` hardcoding `eureka_p4d3_pass` instead of honoring `EUREKA_TEST_DB_URL` (fixed immediately and verified `21/21` in `task-835`).
- Exact `task-828` skip reasons: (1) `paramiko` absent in core API venv, (2) `pypdfium2` absent in core API venv, (3) `pypdfium2/Pillow` absent in core API venv, (4) `EUREKA_TEST_REDIS_URL` unset (subsequently **passed** in `task-835`).
- Cleanup: `docker rm -fv eureka_p4d31_pg16 eureka_p4d31_redis` verified; unrelated containers and host PG `5432` untouched.

---

## 10. Independent Verification Instructions

1. Start disposable `postgres:16-alpine` on `127.0.0.1:5433` (`eureka_migration_disposable`) and `redis:7-alpine` on `127.0.0.1:6389`.
2. Export `POSTGRES_HOST`, `POSTGRES_PORT=5433`, `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, `EUREKA_TEST_DB_URL`, `EUREKA_TEST_REDIS_URL=redis://127.0.0.1:6389/0`, `REDIS_PORT=6389`, `NO_PROXY=127.0.0.1,localhost`.
3. Run `alembic upgrade head` inside `backend/`.
4. Run `pytest tests/test_newspaper_phase4d31_closure.py tests/test_newspaper_phase4d3_hardening.py tests/test_newspaper_phase4d_integration.py -v -rs`.
5. Remove only the disposable containers created for the run.

---

## 11. Outstanding Gaps & External Dependencies

- **API integration blockers:** Shared platform auth/CORS remediation (`S1`–`S10`, external team), DGIPR sign-off on district-role write/retry/statewide permissions, operator retention/evidence policy.
- **Frontend integration items (Phase 5):** Publication slug alias map (`lokmat`↔`lokmat_marathi`, `maharashtratimes`↔`maharashtra_times`), authenticated Next.js image/API proxy, date picker, dynamic page tabs, loading/error states, client-side manual clipping UI.
- **Production deployment dependencies:** Linux CUDA GPU worker container build/smoke, full Celery+Redis+PG16+GPU run, authorized publisher/DGIPR SFTP feed & OpenSSH `sshd` test, orchestration single-worker-mode rule, `P0-L2-02` `ghcr.io` exception on `backend/Dockerfile`.
- **Intentionally deferred:** `24/24 VERIFIED` Marathi GT / CER / WER, formal production OCR engine selection, Document AI (GCP access), *Sakal* real OCR validation, live Celery OS `SIGKILL` worker test, optional DB columns for printed page metadata.
