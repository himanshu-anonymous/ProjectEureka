# Deployment Guide

The EUREKA backend supports the same acquisition and reader contracts used during the Phase 5E and Phase 6 pilots. The production Compose overlay enables server-side rendering, native text evaluation and PaddleOCR Marathi GPU processing. Kaggle credentials, the Kaggle coordinator and local OCR inference are unnecessary for this deployment.

## Runtime flow

```mermaid
flowchart TD
    A[Authorized officer upload] --> C[Validated PDF or image ZIP]
    B[Scheduled publisher SFTP pull] --> C
    C --> D[Private assets and PostgreSQL page outbox]
    D --> E[Control worker dispatches jobs]
    E --> F[GPU worker renders and verifies each page]
    F --> G{Usable native PDF text?}
    G -->|Yes| H[Store native text]
    G -->|No| I[PaddleOCR Marathi on server GPU]
    I --> H
    H --> J[Authenticated image and text APIs]
    J --> K[Newspaper reader and search]
```

The API, control worker and GPU worker share one private asset volume. Celery Beat schedules outbox dispatch, stale lease recovery and, when configured, SFTP polling. The control worker consumes `newspaper_control`; the GPU worker consumes `newspaper_ocr` with concurrency one. The GPU worker checks CUDA availability before consuming jobs. Paddle uses the configured Marathi Devanagari recognition model and tiled page processing. Page completion requires a verified rendered image and usable text. If OCR yields no text, the page is flagged as failed and a successfully rendered image remains visible. Large images receive a derived WebP preview when generation succeeds; the original remains available to the reader.

## 1. Use the server deployment plan

The [server deployment plan](../../deployment/SERVER_DEPLOYMENT_PLAN.md) defines the target architecture. It specifies Linux Mint 22.3, a Python 3.12 environment under `/opt/eureka/backend`, systemd services, PostgreSQL, Redis and Neo4j. Reuse the planned `/etc/eureka/backend.env`, the existing Celery Beat scheduler and the API ingress through Cloudflare Tunnel. Back up the database and private assets before changes.

Confirm the deployed service configuration and approved storage location with the server team. The plan leaves GPU availability, the container runtime and SFTP enablement open. Confirm those items before selecting the worker runtime and enabling the feed.

## 2. Select the OCR runtime

For systemd, integrate the newspaper workers with the existing services. If the team approves Compose, use the two backend Compose files in step 4. The overlay starts its own database and broker services. Resolve service ownership and port bindings before applying it alongside any existing installation.

For GPU OCR, confirm the assigned NVIDIA device, available VRAM and driver with `nvidia-smi`. Match `NEWSPAPER_PADDLE_CUDA_INDEX` to the driver and pinned Paddle wheel. The supplied GPU image defaults to `cu126`. The Compose option requires support for `!override` and the [NVIDIA Container Toolkit](https://docs.nvidia.com/datacenter/cloud-native/container-toolkit/latest/install-guide.html).

The supplied GPU configuration reserves one NVIDIA device, limits dispatched jobs to one globally across uploads and SFTP, processes one page at a time and uses `PP-OCRv5_mobile_det` with `devanagari_PP-OCRv5_mobile_rec` (`mr`). Retain the tested 300 DPI rendering target, 12,000-pixel maximum dimension, 100 million maximum rendered pixels, 10,000 detection candidates and overlapping tiles up to 3,520 × 3,520 pixels with 400-pixel overlap. Tiling activates above a 4,000-pixel page side and is capped at 16 tiles. Verify the assigned device with the `gpu-check` command in step 4. Assess throughput and memory usage on representative full-page editions before changing worker concurrency or GPU allocation.

## 3. Configure server environment and acquisition

For Compose, create a private environment file outside the checkout from [the environment template](../../../backend/newspaper-production.env.example). Review these settings with the backend team.

| Setting | Server-side requirement |
|---|---|
| `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD` | Actual project database name and credentials, consistent with the existing database |
| `REDIS_PASSWORD`, `NEO4J_PASSWORD` | Actual project service credentials |
| `JWT_SECRET_KEY` | Private production API signing secret |
| `CORS_ALLOWED_ORIGINS` | Empty for the MCC proxy, or exact approved browser origins |
| `NEWSPAPER_PADDLE_CUDA_INDEX` | Wheel index compatible with the actual NVIDIA driver and pinned Paddle version |
| `NEWSPAPER_SFTP_SECRET_DIR` | Existing absolute directory outside Git with restricted access |
| `NEWSPAPER_SFTP_ENABLED` | `true` after the publisher feed and pinned credentials are configured |
| `NEWSPAPER_SFTP_HOST`, `NEWSPAPER_SFTP_PORT`, `NEWSPAPER_SFTP_USERNAME`, `NEWSPAPER_SFTP_REMOTE_DIR` | Approved publisher endpoint and account details |
| `NEWSPAPER_SFTP_POLL_INTERVAL_SECONDS`, `NEWSPAPER_SFTP_MAX_FILES_PER_POLL` | Defaults 60 seconds and 10 files, adjustable to the delivery schedule |

Use the team's approved secret management mechanism. Restrict the environment file to authorized administrators. If the asset volume already exists, ensure it is accessible to UID 1000. Confirm the database and private asset storage are included in backup and restoration procedures.

Use a private, randomly generated API signing key of at least 32 characters. The production API rejects the built-in development secret, and the unauthenticated development token endpoint is unavailable. Use URL-safe generated database and Redis passwords for the Compose connection strings. Browser cross-origin access is denied by default when Newspaper is enabled in production. Configure `CORS_ALLOWED_ORIGINS` with exact trusted HTTPS origins only if direct browser access is required.

### Officer uploads

The officer confirms the publication, region and issue date for each file in a batch. A common earliest processing time controls when the jobs become eligible. Both uploads and SFTP deliveries use the same edition validation, hashing and page queue.

### Configure newspaper SFTP on the existing SSH server

EUREKA pulls files over the existing SSH listener on **TCP port 22**. Keep the plan's internal management network or approved Cloudflare Access restrictions. Confirm that the publisher and the control worker each have an authorized route. The adapter connects directly to the configured host and port. If access requires a TCP connector, arrange it with the network team and verify the route from the worker's network.

1. **Check the SSH service.** On the SSH host, run `sudo sshd -T | grep -E '^(port|subsystem) '`. Keep the existing SFTP subsystem if present. If absent, add `Subsystem sftp internal-sftp` once in the global configuration before any `Match` block. Check included configuration files for existing definitions.

2. **Provision separate accounts.** The following example uses `newspaper_drop` for the publisher and `newspaper_pull` for EUREKA. Have the administrator provision both accounts with membership in the dedicated `newspaper_feed` group. Use the approved filesystem location for the feed. Every component of the chroot path must be root-owned and writable only by root. Give the publisher write access inside the chroot and the pull account group read and traverse permissions.

   ```bash
   sudo install -d -o root -g root -m 0755 /srv/eureka-feed /etc/ssh/newspaper-keys
   sudo install -d -o newspaper_drop -g newspaper_feed -m 2750 /srv/eureka-feed/outbound
   ```

   Install each account's authorized public key in a separate root-owned file named after the account under `/etc/ssh/newspaper-keys/` with mode `0644`. Generate the pull key pair through the approved secret management process. Keep the private key accessible only to the control worker.

3. **Restrict the two accounts.** Add these example blocks at the end of the effective SSH configuration. Adapt paths and account names to the approved setup. The pull account uses the SFTP server's read-only mode.

   ```text
   Match User newspaper_drop
       ChrootDirectory /srv/eureka-feed
       AuthorizedKeysFile /etc/ssh/newspaper-keys/%u
       AuthenticationMethods publickey
       DisableForwarding yes
       PermitTTY no
       ForceCommand internal-sftp -d /outbound -u 0027

   Match User newspaper_pull
       ChrootDirectory /srv/eureka-feed
       AuthorizedKeysFile /etc/ssh/newspaper-keys/%u
       AuthenticationMethods publickey
       DisableForwarding yes
       PermitTTY no
       ForceCommand internal-sftp -R -d /outbound
   ```

   See the [OpenSSH server configuration](https://man.openbsd.org/sshd_config#Match) and [SFTP server options](https://man.openbsd.org/sftp-server.8).

4. **Validate before reloading.** Keep the current administrator session open. Run `sudo sshd -t` and check the effective settings for each feed account and an administrator using `sudo sshd -T -C user=ACCOUNT,host=CLIENT_HOST,addr=CLIENT_IP` with actual connection details. After validation, run `sudo systemctl reload ssh` on the planned host and verify a separate administrator login before closing the original session.

5. **Pin the SSH host key.** Obtain the active server public host key and verify its SHA-256 fingerprint independently with the SSH administrator. For an active Ed25519 host key, run `sudo ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub -E sha256` on the SSH host. Put the verified public key in the worker's `known_hosts` using the exact hostname configured below. At port 22 the entry uses `hostname ssh-ed25519 BASE64_PUBLIC_KEY`. If setting `NEWSPAPER_SFTP_HOST_KEY_FINGERPRINT`, use the matching verified fingerprint.

6. **Configure the worker and scheduler.** Use the following example values, replacing the hostname and account with the approved ones. The remote path is relative to the chroot root. For Compose, set `NEWSPAPER_SFTP_SECRET_DIR` to a private directory outside Git containing `known_hosts` and `id_ed25519`. The mount is read-only and must exist even when polling is disabled. Ensure container UID 1000 can read both files and restrict the private key to mode `0600`. For systemd, set `NEWSPAPER_SFTP_KNOWN_HOSTS_PATH` and `NEWSPAPER_SFTP_PRIVATE_KEY_PATH` to absolute paths readable by the worker account.

   ```dotenv
   NEWSPAPER_SFTP_HOST=ssh.example.invalid
   NEWSPAPER_SFTP_PORT=22
   NEWSPAPER_SFTP_USERNAME=newspaper_pull
   NEWSPAPER_SFTP_REMOTE_DIR=/outbound
   NEWSPAPER_SFTP_MAX_FILES_PER_POLL=10
   NEWSPAPER_SFTP_POLL_INTERVAL_SECONDS=60
   NEWSPAPER_SFTP_ENABLED=true
   ```

   Enable polling on Beat and the control worker after the keys, route and feed directory are ready. Set the API's `NEWSPAPER_SFTP_ENABLED` to the same value so MCC reports the correct feed status. The publisher should upload each PDF or image ZIP under a temporary `.part` name, set mode `0640` and rename it to `publication__edition__YYYY-MM-DD.pdf` or the equivalent `.zip` after the transfer finishes. Use canonical publication and regional edition codes. The per-file limit is 100 MiB.

### Hardware-aware OCR performance configuration

The Compose GPU profile enables adaptive resource selection by default. The `newspaper_resource_probe` service reads the effective CPU affinity and cgroup CPU quota, available and total memory in the container environment, and the assigned NVIDIA GPU's VRAM and temperature without loading an OCR model. It atomically writes a private resource plan to the shared newspaper asset volume. Beat and the control, render, reconstruction and GPU workers read this common initial plan before starting. The GPU worker also checks its actual assigned device. On Windows Docker Desktop the probe measures the Linux/WSL2 resource allowance, which can be smaller than the laptop's physical RAM.

The plan automatically selects bounded CPU worker counts, rendering and reconstruction buffers and GPU batch settings. With less than 10 GiB of effective RAM, or less than 7 GiB of available RAM at startup, the plan retains inline rendering/reconstruction and a single GPU worker to reserve memory. Larger systems may select CPU parallelism and larger eligible batches. GPU recognition batch size is fixed when the model is initialized, while tile grouping can shrink between pages based on VRAM, system RAM and temperature, and its in-memory ceiling is reduced after a GPU allocation error. Worker process counts are selected at startup to avoid restarting or duplicating models during active processing. The existing GPU queue remains limited to one inference page across all acquisition sources.

```dotenv
NEWSPAPER_ADAPTIVE_RESOURCES_ENABLED=true
NEWSPAPER_ADAPTIVE_MAX_TILE_BATCH=2
NEWSPAPER_ADAPTIVE_MAX_RECOGNITION_BATCH=4
NEWSPAPER_ADAPTIVE_GPU_MAX_TEMP_C=82
NEWSPAPER_ADAPTIVE_RECHECK_SECONDS=30
```

These are safety ceilings and starting policy values, not measured optimal settings. The adaptive policy uses admission checks during dispatch and before CPU stages, GPU initialization and between tile groups. Low RAM, high CPU load, missing GPU telemetry or thermal pressure pause new work. A pressure-stopped page is durably requeued without consuming an OCR attempt, retaining its verified image. A page may need to repeat interrupted inference. A GPU kernel or model initialization already running cannot be interrupted instantaneously by the application guard. Inspect `resource_wait` logs for the reason. If the machine lacks sufficient headroom, allow it to cool or increase its available resources. Do not treat repeated resource waits as corrupted newspaper data.

For a larger validated GPU, raise batch ceilings only after a representative benchmark and Marathi quality comparison. PaddleOCR 3.4.1 accepts image lists and supports text-recognition batching ([OCR pipeline documentation](https://www.paddleocr.ai/v3.4.1/en/version3.x/pipeline_usage/OCR.html)). The adaptive policy preserves existing rendering DPI, tile dimensions and overlap, model identities, and text acceptance thresholds. CPU reconstruction receives bounded private outbox data (8 MiB serialized threshold), and terminal reconstruction jobs clear the transient data. Oversized output uses inline reconstruction. No migration is required.

For a manual benchmark or a deployment that needs fixed settings, set `NEWSPAPER_ADAPTIVE_RESOURCES_ENABLED=false` and configure these values in the private environment. The GPU profile starts the two optional CPU services, which idle without creating Celery worker pools when disabled.

```dotenv
NEWSPAPER_RENDER_PREFETCH_PAGES=1
NEWSPAPER_RENDER_CONCURRENCY=1
NEWSPAPER_RECONSTRUCTION_BACKLOG=2
NEWSPAPER_RECONSTRUCTION_CONCURRENCY=1
NEWSPAPER_PADDLE_TILE_BATCH_SIZE=1
NEWSPAPER_PADDLE_RECOGNITION_BATCH_SIZE=0
```

Before changing hardware or settings, allow active stages to finish and recreate the resource probe, Beat and newspaper workers so the new plan is applied consistently. Retain the database and shared asset volume. The Beat and reconstruction worker can drain already committed reconstruction jobs even when the new plan selects inline processing. For a fixed manual deployment, first verify no `PENDING` jobs of type `PAGE_RECONSTRUCT` remain.

#### Local benchmark checkpoint

The December 23 laptop baseline used the 26-page Maharashtra Times edition, with 25 warm task executions totaling 965.53 seconds (38.62 seconds/page, 1.55 pages/minute). OCR plus reconstruction accounted for 749.55 seconds. The remaining 215.98 seconds included rendering, native-text checks, previews and task overhead. A scheduling simulation assuming 70% of that overhead could overlap predicted 822.35 seconds and 1.82 pages/minute, without modelling broker polling, contention or extra serialization. It is an illustrative estimate, not measured optimized throughput.

The approved isolated single-page benchmark used the cached models and the same PDF at 300 DPI. Rendering completed in 4.33 seconds at 4,125 × 6,438 pixels, the native-text check took 0.10 seconds and rejected the embedded text, and model initialization took 28.04 seconds. The run stopped deliberately at 1.14 GiB available WSL memory during inference (GPU temperature 80°C, before the 82°C cutoff). It did not report an OOM kill. The original worker was restored and no stored data changed. No completed optimized GPU throughput or accuracy result was obtained. The laptop probe reported 12 CPU threads, about 7.6 GiB effective WSL RAM and 4 GiB GPU VRAM, supporting the conservative inline profile and the new cold-model memory admission check.

Repeat the baseline and optimized runs on actual target hardware using the same pages, recording warm throughput, per-stage timings, CPU/RAM, GPU/VRAM and temperature, failures, completed image/text counts and extracted-text equality. The read-only `scripts/newspaper_single_page_benchmark.py` can measure separate stages for one known PDF page using verified source checksum and cached models. It does not register an edition or persist its text. Use a separately monitored, resource-limited process for real hardware testing.

#### Adaptive laptop validation

On December 24, the local Compose stack selected inline processing and one tile per call. An officer upload and a simulated SFTP delivery each produced a verified page image and 334 characters of native text. The reader returned an exact search match for the feed. Scheduled SFTP polling remained disabled.

A separate one-page Marathi scan rendered successfully and entered `RESOURCE_WAIT` with zero OCR attempts because available RAM was below the cold-model reserve. Temporarily stopping the idle general Celery worker and Neo4j increased available memory to approximately 5.7 GiB. The scheduled retry completed on its first OCR attempt with one tile in 28.34 seconds of inference. The reader showed the page and an exact match for मराठी बातमी. The GPU worker was restarted to release model memory before restoring the other services. All 26 original pages and three synthetic test pages remained complete. This small scan validates recovery and search. A full-size throughput comparison still requires a separate benchmark.

## 4. Build and start the backend services

### Systemd deployment from the server plan

Use the existing API, database, broker and Beat. Install the [newspaper worker dependencies](../../../backend/requirements-newspaper-worker.txt) in the backend virtual environment and apply the checkout's Alembic migrations through the project's release procedure. Give the API and workers the same writable private `NEWSPAPER_STORAGE_ROOT`. Set these shared flags in the planned backend environment.

```dotenv
NEWSPAPER_PIPELINE_ENABLED=true
NEWSPAPER_CONTROL_QUEUE_ENABLED=true
NEWSPAPER_PDF_RENDER_ENABLED=true
NEWSPAPER_PDF_TEXT_EXTRACTION_ENABLED=true
NEWSPAPER_REQUIRE_RENDERED_IMAGE=true
NEWSPAPER_OCR_EXTERNAL_ENABLED=false
```

Set `NEWSPAPER_ADAPTIVE_RESOURCES_ENABLED=false` and use fixed settings from step 3 unless the team has integrated the shared resource probe. For inline processing, set `NEWSPAPER_RENDER_PREFETCH_PAGES=0` and `NEWSPAPER_RECONSTRUCTION_BACKLOG=0`. For parallel stages, run separate `render` and `reconstruct` workers with matching roles. Keep one GPU worker with `NEWSPAPER_WORKER_ROLE=gpu`, `NEWSPAPER_OCR_ENGINE=paddleocr_gpu` and the verified device and Marathi settings from the overlay. Install the matching GPU dependencies and run `python -m eureka.newspaper.production_worker gpu-check` in its service environment before starting the `gpu` worker.

Add a dedicated control service. The example below uses the planned backend paths and a new worker-specific environment file. Put the SFTP endpoint and key paths from step 3 in that private file. Set `NEWSPAPER_SFTP_ENABLED=true` and the polling interval in the shared backend environment so the API, Beat and control worker agree. Keep the general worker on its existing queues.

```ini
[Unit]
Description=EUREKA newspaper control worker
After=network-online.target

[Service]
User=eureka
Group=eureka
WorkingDirectory=/opt/eureka/backend
EnvironmentFile=/etc/eureka/backend.env
EnvironmentFile=/etc/eureka/newspaper-control.env
Environment=PYTHONPATH=/opt/eureka/backend/src:/opt/eureka/backend
Environment=NEWSPAPER_WORKER_ROLE=control
Environment=NEWSPAPER_OUTBOX_MAX_IN_FLIGHT=1
ExecStart=/opt/eureka/backend/.venv/bin/python -m eureka.newspaper.production_worker control
Restart=on-failure
RestartSec=10

[Install]
WantedBy=multi-user.target
```

Save the example as `/etc/systemd/system/eureka-newspaper-control.service`. After active work drains, reload the units and restart affected services to apply the environment. For the new control service and existing scheduler, run the following.

```bash
sudo systemctl daemon-reload
sudo systemctl enable eureka-newspaper-control.service
sudo systemctl restart eureka-newspaper-control.service eureka-beat.service
sudo systemctl is-active eureka-newspaper-control.service eureka-beat.service
```

### Optional Compose deployment

Use this path only for an approved Compose installation. Set `NEWSPAPER_ENV_FILE` to the private environment file and use the existing Compose project name. Run from the checkout root.

```bash
cd backend
compose() {
  docker compose --env-file "${NEWSPAPER_ENV_FILE:?Set the approved private environment file path}" \
    -f docker-compose.yml -f docker-compose.newspaper-production.yml \
    --profile core --profile app --profile worker --profile newspaper-gpu "$@"
}
compose config --quiet
compose build api newspaper_resource_probe newspaper_control newspaper_render newspaper_reconstruct newspaper_gpu_worker newspaper_migrate celery_worker celery_beat
compose run --rm --no-deps newspaper_gpu_worker gpu-check
compose up -d
compose ps -a
compose logs --tail 100 newspaper_resource_probe newspaper_control newspaper_gpu_worker celery_beat newspaper_migrate
```

For a running Compose stack, let active work finish before applying new feed settings with `compose up -d --no-deps --force-recreate newspaper_control celery_beat`. If the enablement flag changed, include `api` in that command to refresh the status shown in MCC.

The one-shot migration service must exit successfully before the API and newspaper services start. Keep a single Beat instance. The overlay scales the existing CPU newspaper OCR worker to zero. GPU packages and model downloads occur on the server. Persist the asset volume, database and model caches. The first OCR job can require model downloads, so allow the approved model distribution endpoints during initialization. The overlay binds PostgreSQL, Redis, Neo4j and FastAPI published ports to server loopback. Configure the project HTTPS ingress on that host (or on the same private Compose network) to reach the API and accommodate the existing 100 MiB file limit plus multipart overhead.

Check service health and the migration revision before enabling acquisition.

```bash
compose ps -a
compose exec -T api alembic current
curl --fail --silent --show-error http://127.0.0.1:8000/api/v1/health
compose exec -T newspaper_control celery -A eureka.core.celery_app.celery_app inspect active_queues --timeout=10
```

Use the actual API port if it differs from 8000. Confirm the migration is at the checkout's Alembic head, PostgreSQL and Redis are reachable, Beat is sending dispatch and recovery tasks, the control worker listens on `newspaper_control`, and the GPU worker listens on `newspaper_ocr`. Check GPU startup logs for the CUDA device confirmation and review any error before submitting real newspapers. Test SFTP with a controlled authorized feed and verify that the expected host key is accepted.

## 5. Configure MCC and production authentication

For the production MCC frontend, set `NEXT_PUBLIC_NEWSPAPER_ENABLED=true` at build time, `NEWSPAPER_INTEGRATION_ENABLED=true` at runtime, and `BACKEND_URL` to the reachable EUREKA API. Keep `NEWSPAPER_DEV_AUTH_BRIDGE_ENABLED=false`. The production identity service must issue a valid backend token to the authenticated officer; the browser pilot used the gated development bridge and production authentication remains an integration dependency.

Before enabling public production access, complete the platform identity review. The legacy Copilot proxy can mint a shared backend token from missing or unsigned identity data if given the backend signing secret. Keep that signing secret out of the frontend until the shared token issuance is secured. The shared MCC demo login, frontend signing-secret fallback, session upgrade and WebAuthn authorization also require the platform owner's production verification. See [local integration acceptance](phase6c-local-acceptance.md) for the local checks and remaining release blockers.

The backend team should coordinate with the frontend and identity owners to validate the token issuer and required officer role and district claims. The Newspaper upload and retry operations currently require DG State Admin authorization. District Collector and DIO Desk accounts may read and search the editions in their assigned district. Test the expected permissions using authenticated sessions issued by the approved identity system. The API signing secret belongs in the authorized issuer/backend secret store.

## 6. Acceptance procedure on the project server

### Verify automatic SFTP acquisition

1. **Test the worker connection.** Run this read-only check from the control worker's runtime. For Compose, use the command below. A successful listing confirms the pinned host key, account and directory access. An empty directory is valid.

   ```bash
   compose exec -T newspaper_control python - <<'PY'
   from eureka.newspaper.sftp_adapter import ParamikoSFTPTransport, SFTPConnectionConfig

   config = SFTPConnectionConfig.from_settings()
   with ParamikoSFTPTransport(config) as transport:
       print("Host verified", transport.host_key_verified)
       print("Entries", len(transport.list_entries(config.remote_dir)))
   PY
   ```

   For systemd, replace the first line of the Compose example with the command below. Keep the Python body and closing `PY`.

   ```bash
   sudo systemd-run --pipe --wait --collect --uid=eureka --gid=eureka \
     --working-directory=/opt/eureka/backend \
     --property=EnvironmentFile=/etc/eureka/backend.env \
     --property=EnvironmentFile=/etc/eureka/newspaper-control.env \
     --setenv=PYTHONPATH=/opt/eureka/backend/src:/opt/eureka/backend \
     /opt/eureka/backend/.venv/bin/python - <<'PY'
   ```

2. **Deliver one new issue.** Use an authorized multi-page scanned Marathi PDF with a publication, region and date absent from EUREKA. From the publisher's SFTP session, use the following example, substituting the actual filename and issue date. Leave the final file in place for a second poll.

   ```text
   cd /outbound
   put issue.pdf lokmat__pune__2026-12-23.pdf.part
   chmod 0640 lokmat__pune__2026-12-23.pdf.part
   rename lokmat__pune__2026-12-23.pdf.part lokmat__pune__2026-12-23.pdf
   ```

3. **Observe the scheduled pull.** Let Beat run without a manual task or officer upload. The default interval is 60 seconds. A file younger than the five-second quiet window can wait until the next poll. Check the Beat schedule entry `poll-newspaper-sftp` and the control worker's `poll_newspaper_sftp_task` on `newspaper_control`.

   ```bash
   # Systemd with the plan's Beat log destination
   sudo grep 'poll-newspaper-sftp' /var/log/eureka/celery-beat.log | tail
   sudo journalctl -u eureka-newspaper-control.service --since '10 minutes ago' | grep poll_newspaper_sftp_task
   ```

   ```bash
   # Compose
   compose logs --since 10m celery_beat newspaper_control | grep -E 'poll-newspaper-sftp|poll_newspaper_sftp_task'
   ```

   With one new file in the feed, expect `acquired` to be 1 and `failed` to be 0. On the next poll expect `deduplicated` to be 1 and `acquired` to be 0. Confirm the existing edition and page job counts stay unchanged on the repeat poll.

4. **Verify the receipt.** Using an authorized officer session, query `GET /api/v1/newspaper/editions?publication_code=lokmat&edition_code=pune&publish_date=2026-12-23` with the actual issue details. Record `edition_id` and check that `source_type` is `sftp_pull`. Confirm the issue appears in MCC and use the acceptance script below to verify the `sftp_pull` source, rendered images and extracted text. Search the reader for a Marathi word visible on the page.

5. **Keep the feed moving.** The worker inspects the first 10 candidate filenames in sorted order by default, including previously acquired files. The publisher should archive confirmed deliveries outside `/outbound` after verification. Set `NEWSPAPER_SFTP_MAX_FILES_PER_POLL` to cover the expected active delivery window and check `total_candidates` against `inspected` in the task result. A full window of old files can prevent later filenames from being reached.

### Verify both acquisition paths

1. Upload a new multi-page scanned Marathi newspaper through the officer interface and record its edition UUID.
2. Use the distinct multi-page issue acquired through the scheduled SFTP check above and its edition UUID.
3. Wait for the two editions to enter a terminal state. Inspect queue logs for GPU initialization and successful page jobs.
4. Use an authorized production API bearer token supplied securely in `EUREKA_ACCEPTANCE_BEARER` and the API origin in `EUREKA_ACCEPTANCE_API_URL`. Run the verification script from `backend/` in the checkout on the server or an authorized administration host with `httpx` installed. The API URL must be the origin, such as `https://your-approved-api-host`, because the script supplies its `/api/v1/newspaper` path. The two UUIDs are the registered edition IDs returned by the upload and edition listing APIs.

   ```bash
   python scripts/verify_newspaper_production.py \
     --direct-edition DIRECT_EDITION_UUID --sftp-edition SFTP_EDITION_UUID \
     --timeout 3600
   ```

   The script validates source type, physical page count, completion, original image bytes and SHA-256, available previews and extracted text for every page. Each scanned acceptance issue must include genuine PaddleOCR output containing Devanagari characters. Native PDF extraction is accepted for pages with usable embedded text.
5. Sign in with a real officer account and open both editions in the reader. Navigate every page, confirm image and Marathi text appear together, and search for known Marathi words from the source newspaper. Compare samples with the original visual page to assess transcription accuracy.
6. Repeat acquisition with the same issue to confirm that duplicates create no new page jobs. Verify that a temporary worker or broker interruption recovers safely in staging, that a failed OCR page retains its rendered image, and that authorized retry works. Verify that unauthorized and out-of-district requests are rejected.
7. Run a representative batch of regional newspaper editions to measure queue latency, pages per minute, GPU memory, render/storage usage and end-to-end completion time. Record the result and actual infrastructure settings before agreeing a production processing window.

## 7. Operational checks and recovery

| Symptom | Check and response |
|---|---|
| GPU worker exits at startup | Inspect GPU driver, container GPU access and the Paddle wheel selection. Repeat `gpu-check` after correcting the runtime. |
| Edition stays queued | Check Redis, the Beat schedule, the control queue and worker readiness. Verify the shared database and asset volume, and inspect the outbox and lease state. |
| SFTP receipt is missing | Check Beat and control flags, the private port 22 route, pinned host key, file permissions, stability, naming and the sorted candidate limit. |
| Reader returns missing image or text | Check the edition/page status, shared asset volume integrity, worker logs and API permissions. |
| API or MCC rejects login | Verify real backend token issuance, expiration, role and district claims, frontend proxy configuration and identity integration. |

Keep the database, original files, rendered images and model caches persistent throughout upgrades. If the Newspaper service must be paused, stop the dedicated Newspaper workers and disable its scheduled acquisition/feature flags in the deployment configuration as appropriate. Coordinate service changes with the team operating the shared backend and keep a single Beat scheduler. Use the existing team's rollback and backup recovery procedures for schema or application changes. Preserve the existing persistent volumes and data during rollback.

## 8. Deployment handover evidence

Record the deployed commit, environment and runtime versions, selected CUDA wheel, GPU model and VRAM, service configuration validation and migration result, service health, scheduled SFTP acquisition and duplicate counts, acceptance edition IDs and page counts, verified images and extracted text, frontend role/search checks, measured throughput and any remaining blocker. Share sanitized logs and test results with the project team. Keep actual secrets and private newspaper content in their approved systems.

## Preparation evidence

The five local Phase 6B tests passed, including PostgreSQL-backed acceptance for PDF and ZIP officer uploads and simulated SFTP. Across four editions, eight physical pages were rendered or materialized as verified images and served through authenticated API endpoints with synthetic Marathi text from an injected engine. GPU configuration guards, control queue scheduling and missing-render rejection were also tested. Compose configuration was validated with non-secret test values. Of 37 existing worker, rendering, SFTP and preview regression tests, 36 passed; the optional Document AI import check failed because `google.cloud.documentai` is absent from the local environment. No PaddleOCR inference ran locally. The live project GPU, actual publisher SFTP and production officer session still require server acceptance.

## Repository checkpoint

The development work is preserved on `feature/newspaper-ingestion-ocr` in the following local commits.

| Commit | Content |
|---|---|
| `3c05812` | Backend image delivery, processing, production GPU deployment and acceptance tests |
| `a2f3337` | Development pilot orchestration, remote GPU packaging and verified result import |
| `508003a` | MCC reader, search, clipping, officer operations and frontend tests |

At this checkpoint, a fresh run passed 54 newspaper frontend tests and 20 focused backend pilot and operations tests. The production deployment and server acceptance are deferred until project-server access is available. The private runtime assets, credentials, GPU results and database remain in their existing workstation locations outside Git.

The subsequent [local integration and security acceptance](phase6c-local-acceptance.md) records the broader regression suite, including the real PostgreSQL/Redis/Celery workflow and security hardening. Use those results as the local baseline for server acceptance.

## Handover prompt for the backend team

Copy the following prompt into the team's own development assistant while it has access to the EUREKA checkout and the authorized project-server environment.

> We need to deploy the EUREKA Newspaper module on our actual project server, with automatic Marathi PaddleOCR. Start with `docs/deployment/SERVER_DEPLOYMENT_PLAN.md`. Read `docs/features/newspaper/deployment-guide.md`, `docs/features/newspaper/phase6c-local-acceptance.md`, `backend/docker-compose.yml`, `backend/docker-compose.newspaper-production.yml`, `backend/newspaper-production.env.example`, `backend/Dockerfile.newspaper-gpu-worker`, `backend/src/eureka/newspaper/production_worker.py` and `backend/scripts/verify_newspaper_production.py`.
>
> Use the planned systemd services and private network as the baseline. Confirm the approved storage, assigned GPU and driver, worker runtime, SSH route and identity integration with the server team. Use the approved secret store. Preserve existing deployment data, service dependencies and project conventions, and back up the persistent database and assets before changes. Keep credentials outside Git and assistant logs.
>
> Integrate the newspaper workers with the existing deployment. Use Compose only if approved. Verify Paddle GPU runtime compatibility with `gpu-check`, retain the tested Marathi OCR and rendering parameters, configure the shared private asset storage, run Alembic migrations, and start the API, control worker, GPU worker and single Celery Beat scheduler. Configure SFTP on the existing SSH listener on port 22 as described in step 3. Verify host identity, separate publisher and read-only pull access, automatic Beat polling, the edition receipt and deduplication using step 6. Keep OCR on the project GPU, with external OCR and CPU fallback disabled. Validate API health, queue routing, service startup, migration revision, persistence and HTTPS connectivity.
>
> Coordinate MCC feature flags and real officer authentication with the frontend and identity owners. Resolve the outstanding shared authentication issues before public production exposure. Upload a new scanned Marathi issue as an authorized officer and acquire another issue through the scheduled SFTP feed. Verify all physical pages render, PaddleOCR extracts Marathi text on the server GPU, the text is imported automatically, and both editions appear and are searchable in MCC. Run `backend/scripts/verify_newspaper_production.py` with the two edition UUIDs and an approved API session. Exercise duplicate handling, retry/recovery and district authorization, and measure GPU and processing throughput using representative authorized regional editions.
>
> Deliver the finalized server configuration and sanitized acceptance evidence, including exact commit, GPU/driver/CUDA selection, services and migrations, both edition results, page counts, rendering and text integrity, Marathi search, authorization checks, performance observations, and any remaining deployment blockers. Keep Git changes scoped and reviewable, and coordinate any shared-platform changes with their owners.
