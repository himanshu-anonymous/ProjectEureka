"""Opt-in local pilot coordinator. All OCR inference runs in private Kaggle jobs."""
from datetime import date
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import time
import uuid
from zipfile import ZipFile

from newspaper_local import pilot_root
from newspaper_kaggle import build_package, build_image_package, digest, import_verified, read_batch, require

MAX_BATCH_PAGES = 45
POLL_SECONDS = 20
RETRY_SECONDS = 300


def write_json(path, data):
    temporary = path.with_suffix(".part")
    temporary.write_text(json.dumps(data, indent=2), encoding="utf8")
    temporary.replace(path)


class KaggleCLI:
    def __init__(self, owner):
        require(re.fullmatch(r"[a-z0-9][a-z0-9_-]{1,39}", owner), "Invalid Kaggle account")
        self.owner = owner
        self.executable = shutil.which("kaggle")
        require(self.executable, "Install the official Kaggle CLI")
        self.env = dict(os.environ)
        self.env["KAGGLE_CONFIG_DIR"] = str(pilot_root() / "kaggle-auth")
        self.env["PYTHONIOENCODING"] = "utf-8"
        self.env["PYTHONUTF8"] = "1"

    def call(self, *args, timeout=180):
        result = subprocess.run([self.executable, *map(str, args)], env=self.env,
                                capture_output=True, encoding="utf8", errors="replace", timeout=timeout)
        return result.returncode, result.stdout + "\n" + result.stderr

    def checked(self, *args, timeout=180):
        status, output = self.call(*args, timeout=timeout)
        if status:
            # Provider output may contain private URLs or credentials. Keep diagnostics bounded and generic.
            raise RuntimeError(f"Kaggle {args[0]} {args[1]} failed (exit {status})")
        return output

    def submit(self, *args):
        status, output = self.call(*args)
        if status:
            match = re.search(r"\b(400|403|409|429) Client Error\b", output)
            if match:
                raise RejectedSubmission(int(match.group(1)))
            raise RuntimeError(f"Kaggle {args[0]} {args[1]} outcome uncertain")

    def dataset_status(self, ref):
        status, output = self.call("datasets", "status", ref, "--format", "json", timeout=60)
        if status:
            if "403 Client Error" in output or "404 Client Error" in output:
                return None
            raise RuntimeError("Unable to check Kaggle dataset status")
        return json.loads(output.strip())["status"].lower()

    def kernel_status(self, ref):
        status, output = self.call("kernels", "status", ref, timeout=60)
        if status:
            if "Cannot access kernel" in output:
                return None
            raise RuntimeError("Unable to check Kaggle notebook status")
        match = re.search(r'KernelWorkerStatus\.([A-Z_]+)', output)
        require(match, "Unexpected Kaggle notebook status")
        return match.group(1)


class RejectedSubmission(RuntimeError):
    def __init__(self, status):
        self.status = status
        super().__init__(f"Kaggle rejected submission: HTTP {status}")


def pending_edition(excluded_editions=()):
    from sqlalchemy import select
    from eureka.core.database import sync_db_context
    from eureka.newspaper.models import NewspaperEdition, NewspaperPage
    with sync_db_context() as db:
        editions = db.scalars(select(NewspaperEdition).where(
            NewspaperEdition.pages.any(NewspaperPage.status == "REMOTE_PENDING")
        ).order_by(NewspaperEdition.created_at)).all()
        for edition in editions:
            if str(edition.id) in excluded_editions:
                continue
            pages = list(edition.pages)
            if any(p.status not in {"COMPLETED", "FAILED", "REMOTE_PENDING"} for p in pages):
                continue
            pending = sorted((p for p in pages if p.status == "REMOTE_PENDING"),
                             key=lambda p: p.page_number)[:MAX_BATCH_PAGES]
            if not pending:
                continue
            return dict(
                edition_id=str(edition.id), publication=edition.publication.code,
                publish_date=edition.publish_date.isoformat(), edition_code=edition.edition_code,
                source_key=edition.original_asset_key, source_sha256=edition.original_sha256,
                expected_page_count=edition.expected_page_count,
                pages=[dict(id=str(p.id), physical_page=p.page_number,
                            claim_time=p.claimed_at.isoformat(), image_key=p.rendered_image_key,
                            image_sha256=p.rendered_image_sha256) for p in pending],
            )
    return None


def prepare_batch(spec, owner):
    from eureka.newspaper.storage import LocalNewspaperStorage
    key = digest(json.dumps(spec, sort_keys=True).encode())[:28]
    root = pilot_root()
    folder = root / "remote-ocr" / key
    folder.mkdir(parents=True, exist_ok=True)
    state_path = folder / "state.json"
    if state_path.exists():
        return folder, json.loads(state_path.read_bytes())
    dataset = folder / "dataset"
    notebook = folder / "notebook"
    dataset.mkdir(exist_ok=True)
    notebook.mkdir(exist_ok=True)
    assets = (root / "assets").resolve()
    storage = LocalNewspaperStorage(assets)
    original = storage.read_bytes(spec["source_key"], expected_sha256=spec["source_sha256"])
    source = (assets / spec["source_key"]).resolve()
    require(source.is_relative_to(assets), "Invalid source path")
    require(digest(original) == digest(source.read_bytes()), "Source changed during packaging")
    numbers = [p["physical_page"] for p in spec["pages"]]
    code = spec["publication"]
    day = date.fromisoformat(spec["publish_date"])
    if source.suffix.lower() == ".pdf":
        build_package({code: source}, selections={code: (spec["expected_page_count"], numbers)},
                      output=dataset, publish_date=day, edition_code=spec["edition_code"])
    elif source.suffix.lower() == ".zip":
        images = {page["physical_page"]: (Path(page["image_key"]).suffix.lower(),
                   storage.read_bytes(page["image_key"], expected_sha256=page["image_sha256"]))
                  for page in spec["pages"]}
        build_image_package(code, spec["source_sha256"], images, output=dataset,
                            publish_date=day, edition_code=spec["edition_code"])
    else:
        raise ValueError("Unsupported source package")
    (dataset / "eureka45.ipynb").replace(notebook / "eureka45.ipynb")
    dataset_ref = owner + "/eureka-ocr-data-" + key
    kernel_ref = owner + "/eureka-ocr-gpu-" + key
    write_json(dataset / "dataset-metadata.json", {
        "title": "Eureka OCR Data " + key, "id": dataset_ref, "licenses": [{"name": "unknown"}],
    })
    write_json(notebook / "kernel-metadata.json", {
        "id": kernel_ref, "title": "Eureka OCR GPU " + key, "code_file": "eureka45.ipynb",
        "language": "python", "kernel_type": "notebook", "is_private": True,
        "enable_gpu": True, "enable_tpu": False, "enable_internet": True,
        "dataset_sources": [dataset_ref], "competition_sources": [], "kernel_sources": [], "model_sources": [],
    })
    state = dict(spec=spec, ref=kernel_ref, dataset_ref=dataset_ref, stage="prepared",
                 input_sha256=digest((dataset / "eureka45_input.zip").read_bytes()))
    write_json(state_path, state)
    return folder, state


def save_stage(folder, state, stage):
    state["stage"] = stage
    state["updated_at"] = time.time()
    write_json(folder / "state.json", state)
    print(f"{state['ref']} {stage}", flush=True)


def import_batch(folder, state):
    from sqlalchemy import select
    from eureka.core.database import sync_db_context
    from eureka.newspaper.models import NewspaperEdition, NewspaperPage
    spec = state["spec"]
    archive = folder / "dataset" / "eureka45_input.zip"
    require(digest(archive.read_bytes()) == state["input_sha256"], "Input archive changed")
    expected = {(spec["publication"], p["physical_page"]) for p in spec["pages"]}
    output = folder / "results" / "eureka45_results.zip"
    results = read_batch(output, state["result_sha256"], input_archive=archive, expected_pages=expected)
    with ZipFile(archive) as z:
        manifest = json.loads(z.read("eureka45.json"))
    require(manifest["publish_date"] == spec["publish_date"] and manifest["edition_code"] == spec["edition_code"],
            "Edition identity mismatch")
    with sync_db_context() as db:
        edition = db.get(NewspaperEdition, uuid.UUID(spec["edition_id"]))
        require(edition is not None and edition.original_sha256 == spec["source_sha256"]
                and edition.publication.code == spec["publication"]
                and edition.edition_code == spec["edition_code"]
                and edition.publish_date.isoformat() == spec["publish_date"], "Edition changed")
        rows = {}
        for record in spec["pages"]:
            page = db.scalars(select(NewspaperPage).where(
                NewspaperPage.id == uuid.UUID(record["id"]), NewspaperPage.edition_id == edition.id
            ).with_for_update()).one()
            require(page.page_number == record["physical_page"]
                    and (page.status == "COMPLETED" or page.claimed_at.isoformat() == record["claim_time"]),
                    "Page changed after submission")
            rows[(spec["publication"], page.page_number)] = edition, page, None
        import_verified(db, rows, results, True, remote=True)
    save_stage(folder, state, "imported")


def fail_batch(folder, state):
    from sqlalchemy import select
    from eureka.core.database import sync_db_context
    from eureka.newspaper.models import NewspaperPage
    from eureka.newspaper.processing import refresh_edition_status
    spec = state["spec"]
    with sync_db_context() as db:
        for record in spec["pages"]:
            page = db.scalars(select(NewspaperPage).where(
                NewspaperPage.id == uuid.UUID(record["id"]),
                NewspaperPage.edition_id == uuid.UUID(spec["edition_id"]),
            ).with_for_update()).one()
            if page.status == "REMOTE_PENDING" and page.claimed_at.isoformat() == record["claim_time"]:
                page.status = "FAILED"
                page.last_error = "[OCR_REMOTE_FAILED] The remote GPU batch failed. Retry this page to queue another batch."
        db.flush()
        refresh_edition_status(db, uuid.UUID(spec["edition_id"]))
    save_stage(folder, state, "failed")


def submit(cli, folder, state, previous, *args):
    try:
        cli.submit(*args)
    except RejectedSubmission as error:
        # A definite service rejection can be retried later. An ambiguous network outcome
        # remains in the requested state so that polling can reconcile it.
        if error.status in {403, 429}:
            state["retry_at"] = time.time() + RETRY_SECONDS
            save_stage(folder, state, previous)
        elif error.status in {400, 409}:
            save_stage(folder, state, "remote_failed")
        raise


def advance(cli, folder, state):
    ref, stage = state["ref"], state["stage"]
    dataset_ref = state.get("dataset_ref", ref)
    require(ref.startswith(cli.owner + "/") and dataset_ref.startswith(cli.owner + "/"), "Kaggle owner changed")
    if state.get("retry_at", 0) > time.time():
        return
    state.pop("retry_at", None)
    if stage == "prepared":
        # Record intent before the network call; a restart reconciles rather than blindly resubmitting.
        save_stage(folder, state, "dataset_requested")
        if cli.dataset_status(dataset_ref) is None:
            submit(cli, folder, state, "prepared", "datasets", "create", "-p", folder / "dataset", "-t", "-q")
        return
    if stage == "dataset_requested":
        status = cli.dataset_status(dataset_ref)
        if status != "ready":
            if status in {"error", "failed"}:
                save_stage(folder, state, "remote_failed")
            return
        metadata = folder / "metadata"
        metadata.mkdir(exist_ok=True)
        cli.checked("datasets", "metadata", dataset_ref, "-p", metadata)
        info = json.loads((metadata / "dataset-metadata.json").read_bytes())["info"]
        require(info["isPrivate"] is True, "Remote dataset is not private")
        save_stage(folder, state, "dataset_ready")
        return
    if stage == "dataset_ready":
        save_stage(folder, state, "kernel_requested")
        if cli.kernel_status(ref) is None:
            submit(cli, folder, state, "dataset_ready", "kernels", "push", "-p", folder / "notebook",
                   "--accelerator", "NvidiaTeslaT4", "-t", "3600")
        return
    if stage in {"kernel_requested", "queued", "running"}:
        status = cli.kernel_status(ref)
        if status in {"ERROR", "CANCELLED", "FAILED"}:
            save_stage(folder, state, "remote_failed")
            return
        if status == "COMPLETE":
            logs = cli.checked("kernels", "logs", ref)
            hashes = re.findall(r"eureka45_results\.zip\s+([0-9a-f]{64})", logs)
            require(len(set(hashes)) == 1, "Missing or ambiguous result checksum")
            state["result_sha256"] = hashes[0]
            save_stage(folder, state, "downloading")
        elif status is not None:
            next_stage = "queued" if status == "QUEUED" else "running"
            if stage != next_stage:
                save_stage(folder, state, next_stage)
        return
    if stage == "downloading":
        output = folder / "results"
        output.mkdir(exist_ok=True)
        cli.checked("kernels", "output", ref, "-p", output,
                    "--file-pattern", "^eureka45_results[.]zip$", "-o", "-q")
        require((output / "eureka45_results.zip").is_file(), "Result archive missing")
        save_stage(folder, state, "downloaded")
        return
    if stage == "downloaded":
        import_batch(folder, state)
    if stage == "remote_failed":
        fail_batch(folder, state)


def tick(cli, max_active=1):
    spool = pilot_root() / "remote-ocr"
    spool.mkdir(parents=True, exist_ok=True)
    active = []
    for path in sorted(spool.glob("*/state.json")):
        state = json.loads(path.read_bytes())
        if state["stage"] in {"imported", "failed"}:
            continue
        active.append(state["spec"]["edition_id"])
        try:
            advance(cli, path.parent, state)
        except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
            print(f"Remote OCR waiting for {state['ref']}: {type(exc).__name__}: {exc}", flush=True)
    if len(active) >= max_active:
        return
    spec = pending_edition(active)
    if spec:
        folder, state = prepare_batch(spec, cli.owner)
        advance(cli, folder, state)


def run(owner):
    from sqlalchemy import text
    from eureka.core.database import sync_engine
    cli = KaggleCLI(owner)
    max_active = int(os.environ.get("EUREKA_KAGGLE_MAX_ACTIVE_BATCHES", "1"))
    require(1 <= max_active <= 2, "Pilot supports one or two active batches")
    # A PostgreSQL session lock prevents two coordinator processes racing the same durable spool.
    with sync_engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
        require(connection.scalar(text("select pg_try_advisory_lock(620260601)")),
                "Another remote OCR coordinator is running")
        try:
            while True:
                try:
                    tick(cli, max_active)
                except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
                    print(f"Remote OCR waiting: {type(exc).__name__}: {exc}", flush=True)
                time.sleep(POLL_SECONDS)
        finally:
            connection.execute(text("select pg_advisory_unlock(620260601)"))
