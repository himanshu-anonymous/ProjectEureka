# Phase 6 — Automatic remote newspaper OCR

## Decision

Use Kaggle GPU batch execution for the authorized development pilot. The official Kaggle CLI supports private datasets, notebook submissions, status checks and output downloads. GPU availability and weekly quota restrict its suitability for a continuously available officer-facing service. Retain the existing dedicated Linux CUDA worker as the deployment route for predictable production capacity.

- [Kaggle GPU usage and quota](https://www.kaggle.com/docs/efficient-gpu-usage)
- [Kaggle CLI notebook commands](https://github.com/Kaggle/kaggle-cli/blob/main/docs/kernels.md)
- [Kaggle CLI dataset commands](https://github.com/Kaggle/kaggle-cli/blob/main/docs/datasets.md)

## Workflow

Both direct upload and SFTP register editions through the existing acquisition service and create page-processing outbox jobs. The server renders images, creates previews and applies the native PDF text gate. It groups pages requiring OCR by edition, then sends an immutable package to a private Kaggle dataset. A private GPU notebook uses the verified PaddleOCR model once for the batch. The server polls the remote job, validates the returned archive against the manifest and source identities, and persists verified text using the existing page claim and completion operations.

The server performs orchestration, transfers, native PDF text extraction and validation. PaddleOCR inference takes place exclusively on the remote GPU. The officer can read available images while waiting for OCR. Production authentication, role scope and storage paths stay within the existing Newspaper feature.

## Implementation checkpoints

| Checkpoint | Acceptance | Status |
|---|---|---|
| 6.1 | Official CLI authenticated with a private configuration outside Git | Complete on this workstation; authorized account access verified |
| 6.2 | Reusable edition manifest and remote GPU entry point | Manifest supports variable page counts and preserves old batch compatibility; tests passed |
| 6.3 | Durable server-side batch dispatch and polling | Implemented for the local pilot; private dataset and GPU submission verified |
| 6.4 | Validated result import and visible remote waiting state | Complete for both pilot editions; exact archive-to-API text verified |
| 6.5 | End-to-end new upload and controlled SFTP receipt | Complete for the two one-page PDF acceptance samples, including live Marathi search |

## Reliability and privacy acceptance

- Use deterministic job identifiers tied to edition identity, source hash and physical page set. Preserve submission and result state across process restarts. Reconcile a timed-out submission before attempting another remote run.
- Submit private datasets and private GPU notebooks, with one bounded batch per edition. Keep server database and JWT credentials out of Kaggle.
- Persist validated results using the existing lifecycle. Reject missing or duplicate pages and mismatched source, physical-page or payload identities. Existing completed native or OCR text remains protected.
- When GPU quota or service availability blocks a run, retain the queue and readable images. Resume according to bounded polling and backoff. Avoid local OCR and repeated notebook creation.
- The pilot must use the existing account only for authorized newspaper data. Production use needs an approved organization-controlled remote GPU service, storage policy and retention arrangement.

## Current workstation

Official Kaggle CLI 2.2.6 is installed via uv in an isolated tool environment. Configure it with `KAGGLE_CONFIG_DIR=%LOCALAPPDATA%\EurekaNewspaper5E\kaggle-auth`. The approved account is authenticated on this workstation. The server obtains its credential from this private directory or a deployment secret store. Never include credentials in the submitted notebook, dataset, source tree or logs.

Start the existing pilot database and API/web processes, then use two terminals from the repository root.

```powershell
backend/.venv/Scripts/python.exe backend/scripts/newspaper_local.py remote-worker
```

```powershell
$env:EUREKA_KAGGLE_OWNER = 'aryanmohite0'
backend/.venv/Scripts/python.exe backend/scripts/newspaper_local.py remote-coordinator
```

The remote worker runs native PDF extraction and renders previews. Its fallback only signals remote pending. The coordinator scans that status and submits private datasets and separate private notebooks. The private durable spool is `%LOCALAPPDATA%\EurekaNewspaper5E\remote-ocr`. A PostgreSQL session lock prevents simultaneous coordinators. Its default maximum is one active batch with optional `EUREKA_KAGGLE_MAX_ACTIVE_BATCHES=2` for the two acceptance jobs. Stop a worker with Ctrl+C and restart using the same spool. Never delete an active spool.

The reader polls an active page's extraction state every 15 seconds. A remote-pending page is image-ready when rendering succeeds, and the admin progress panel shows the work as pending. Two one-page samples use the original dates and edition code `mumbai-city-phase6-test` so the original 60-page demonstration remains distinct. The Lokmat sample arrived through the authenticated upload form. Loksatta arrived through the pinned loopback SFTP service. Their source types and pending page counts were checked through the API.

Kaggle rejected the first notebook title because it matched the newly created dataset title. The coordinator now generates distinct Data and GPU resource names. The original private dataset was reused after confirming the rejected notebook had not been created. Windows CLI logging uses UTF-8 so the returned GPU result checksum can be parsed.

The two private submissions are [Lokmat officer upload](https://www.kaggle.com/code/aryanmohite0/eureka-ocr-gpu-e31068c200f1aecb4df935fae3ca) and [Loksatta SFTP receipt](https://www.kaggle.com/code/aryanmohite0/eureka-ocr-gpu-b26d6e14fc96aa576ade3b2ebc3c). Kaggle accepted both as T4 GPU jobs. At the recorded checkpoint both remained queued, with no saved execution logs. The coordinator recovered the same job identifiers on restart and continues polling them. Twenty-four focused backend tests and 54 frontend tests passed, and TypeScript checking passed. The new result mapping test covers a nonconsecutive physical page selection.

### Acceptance results

Both private Kaggle notebooks subsequently reported `COMPLETE`. The durable spool recorded `imported` without manual intervention. Both editions and their pages reported `COMPLETED` through the authenticated API. The API text matched the checksum-verified result archives exactly.

| Sample | Source | OCR characters | Devanagari characters | Reader exact search |
|---|---|---:|---:|---|
| Lokmat | Officer direct upload | 10,555 | 8,241 | जीवनशैली |
| Loksatta | Pinned loopback SFTP pull | 11,177 | 8,931 | आवृत्ती |

Both reader panels displayed PaddleOCR attribution, the correct page preview, and highlighted matching Marathi text. All OCR inference took place on Kaggle. Phase 5E's original 60-page catalogue remains available. The automatic workflow is accepted for this controlled PDF pilot. Live ZIP GPU execution, production infrastructure and licensed publisher connectivity remain unverified.

## Production GPU deployment

The server can process the same acquisition outbox with the existing `PaddleOCRGPUEngine`, through the `newspaper_gpu_worker` service in `backend/docker-compose.yml` and `backend/Dockerfile.newspaper-gpu-worker`. Set the active worker to `NEWSPAPER_OCR_ENGINE=paddleocr_gpu`, `NEWSPAPER_PIPELINE_ENABLED=true`, `NEWSPAPER_WORKER_ROLE=gpu`, `NEWSPAPER_PADDLE_DEVICE=gpu:0` and select the CUDA wheel for the server's NVIDIA driver. The GPU worker rejects CPU fallback. It evaluates native PDF text first and uses the GPU only when necessary.

Before production activation, wire the feature flag and shared private newspaper asset volume into the API container, enable the frontend integration against real authenticated sessions, configure the SFTP credentials and pinned host identity, and schedule the existing SFTP polling task. The current VPS Compose file does not define the Newspaper GPU worker. Integrate the worker into the deployment configuration and validate on the actual GPU host. Run only one worker mode on the dedicated newspaper queue, and check that database migrations, Redis, shared storage, and model-cache persistence are available. Kaggle account credentials and the development coordinator are unnecessary for this dedicated-server configuration.

The dedicated EUREKA deployment overlay and server acceptance procedure are now documented in the [Deployment Guide](deployment-guide.md).
