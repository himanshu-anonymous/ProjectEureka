# Phase 5E local newspaper pilot

The Mumbai City issues dated 13 December 2026 are registered in a persistent, isolated PostgreSQL 16 development database. This pilot uses 150 DPI rendering and one local worker. It does not measure production OCR accuracy or Celery throughput.

| Issue | Receipt | Physical pages | PNG / WebP | Native text |
|---|---|---:|---:|---:|
| Lokmat | Direct upload | 12 | 12 / 12 | 0 |
| Loksatta | Pinned loopback SFTP | 23 | 23 / 23 | 0 |
| Maharashtra Times | Direct upload | 25 | 25 / 25 | 1 |

Original PDFs used 73.8 MiB, PNGs 346.4 MiB and previews 55.3 MiB. The single accepted page contains English advertising copy with imperfect spacing. Search for **fragrance** in Maharashtra Times to find physical page 2. The other 59 pages need OCR. With native-only extraction they remain readable and report failed extraction. Repeating a retry cannot supply missing OCR.

## Kaggle import follow-up

### Completed remote GPU batch — 22 December 2026

The private [Kaggle version 1](https://www.kaggle.com/code/aryanmohite0/eureka-mumbai-45-paddleocr-gpu?scriptVersionId=386091999) completed all 45 outstanding pages on Tesla T4 GPUs in 980.9 seconds. The downloaded `eureka45_results.zip` in Downloads matched SHA-256 `86c8984243a4e5762b9dfdbe9c830bd7496d49fefcd98a77434f5eb04369f1a3`. The importer validated all page mappings, text and evidence before committing 635,269 characters. A subsequent check returned zero pending imports for both batches. All three editions report COMPLETED, with 59 PaddleOCR pages and one native PDF page. The reader displayed all 23 Loksatta and 25 Maharashtra Times pages with the expected extraction method. Searching for **जन्मशताब्दी** returned Maharashtra Times physical page 25 and highlighted the extracted word. All new OCR ran remotely. Recognition accuracy remains unmeasured, and Maharashtra Times page 10 contains only one Devanagari character.

The result-import commands are `check45` and `import45` with `--archive` pointing to the downloaded ZIP and `--sha256` set to the checksum above. Repeating the import validates and skips matching completed records.

The initial native-only figures above describe the first run. The pilot now holds 14 imported PaddleOCR pages, one native PDF text page and 45 pages awaiting remote extraction. The native-only worker still handles new uploads. It cannot generate missing OCR.

The Phase 4D.2 archive matched the recorded checksum. Import checked the three original PDFs against storage and database hashes, matched physical page numbers and compared each text file to column-aware evidence. The import used the existing retry, claim and completion operations in one transaction. A subsequent check found zero pending imports. The original high-resolution evidence remains in the private archive. Its coordinates do not directly match the 150 DPI reader images.

The reader displayed all 12 Lokmat pages, Loksatta page 10 and Maharashtra Times page 15 with PaddleOCR attribution. The displayed Devanagari counts matched the archive. Searching **जीवनशैली** in Lokmat returned pages 1 and 9 and navigating to page 1 highlighted the word. Recognition errors remain visible. This check establishes delivery, without establishing transcription accuracy.

Run `backend/.venv/Scripts/python.exe backend/scripts/newspaper_kaggle.py check` from the repository root to compare the pilot with the pinned archive. The `import` action skips identical results and refuses conflicting records. The `package` action rebuilds a matching ZIP and notebook under `%LOCALAPPDATA%\EurekaNewspaper5E\kaggle45`. Keep each pair together because the notebook verifies the manifest and input hashes.

The private batch contains Loksatta physical pages 1–9 and 11–23 and Maharashtra Times pages 1, 3–14 and 16–25. The subset index is used only for rendering. The result record and OCR evidence use the original physical number. All 45 reduced-size page renders matched their originals during packaging.

For an authorized remote run, attach `eureka45_input.zip` as a private dataset and import `eureka45.ipynb` into a private Kaggle GPU session. The notebook targets the previous CUDA 13.0 environment, downloads dependencies and models, and checks for GPU support. The final cell can resume verified pages within that session. Retain `eureka45_results.zip` and its printed checksum for a separate review and import. The existing import action accepts only the earlier 14-page archive. No new remote execution was verified during packaging.

## Restart this workstation

Start Docker Desktop, then run `docker start eureka-newspaper-5e` if stopped. Wait for `docker exec eureka-newspaper-5e pg_isready -U postgres -d eureka_newspaper_5e` to report readiness. From the repository root, run each of these long-lived commands in its own terminal.

```powershell
backend/.venv/Scripts/python.exe backend/scripts/newspaper_local.py api
backend/.venv/Scripts/python.exe backend/scripts/newspaper_local.py worker
backend/.venv/Scripts/python.exe backend/scripts/newspaper_local.py web
```

Open [the reader](http://127.0.0.1:3535/newspaper). The web process generates a new session secret at startup. For local demo sign-in, enter the demo officer ID `admin` before selecting the simulated JanParichay SSO tab. The default Director has no Newspaper permission. Never expose the development login or services outside loopback.

The API uses port 8535 and the database uses port 55435 with volume `eureka_newspaper_5e_pg`. Keep the volume and `%LOCALAPPDATA%\EurekaNewspaper5E` together. That folder holds private assets, a database key and Python 3.11 worker packages. Do not commit or sync them. The earlier system-Python package folder named `worker` is unused. Stop the three processes with Ctrl+C and the database with `docker stop eureka-newspaper-5e` to preserve data.

The `migrate` command applied existing migrations through 007 during initial setup. Normal restarts need no reimport. Optional actions `lokmat`, `maharashtratimes` and `sftp` read the selected issues from the local Downloads archive. The last action serves only Loksatta in memory over a temporary authenticated loopback SFTP connection. A socket-close warning occurred during shutdown, with one successful registration and zero failed files. Continuous polling is disabled. No publisher or DGIPR connection was tested.

## Verification

The admin reader displayed all three issues, an exact search result and the native text panel. A real Lokmat keyboard selection produced an original-resolution clip and a PNG download event. Uploading the same PDF through the form reported an existing issue. The proxy duplicate response queued zero jobs. Admin retry requeued Lokmat page 1. The API restart retained previously acquired data.

Collector and DIO requests through the proxy returned three issues for MH-01 and none for MH-07. Both roles received HTTP 403 on retry and no receipt metadata. The Director saw the forbidden screen. Targeted checks passed for 54 frontend tests and seven backend tests, TypeScript and scoped ESLint. Full production authentication, a live feed, Marathi OCR and a full machine restart remain unverified.
