"""Windows local newspaper pilot. Run with backend/.venv/Scripts/python.exe."""
import hashlib
import os
from pathlib import Path
import sys
import time
import zipfile

BACKEND = Path(__file__).resolve().parents[1]
URL = "http://127.0.0.1:8535"
ISSUES = {
    "lokmat": ("Lokmat", "Lokmat_Mumbai 13-12.pdf", 12),
    "loksatta": ("Loksatta", "Loksatta-Mumbai 13-12.pdf", 23),
    "maharashtratimes": ("Maharashtra Times", "MT-Mumbai 13-12.pdf", 25),
}


def pilot_root():
    """Resolve the private Windows pilot directory only for local operations."""
    local_app_data = os.environ.get("LOCALAPPDATA")
    if not local_app_data:
        raise RuntimeError("The local newspaper pilot requires LOCALAPPDATA.")
    return Path(local_app_data) / "EurekaNewspaper5E"


def configure():
    root = pilot_root()
    password = (root / "db.key").read_text().strip()
    assert len(password) == 64 and password.isalnum()
    os.environ.update(
        DATABASE_URL=f"postgresql://postgres:{password}@127.0.0.1:55435/eureka_newspaper_5e",
        NEWSPAPER_STORAGE_ROOT=str(root / "assets"),
        NEWSPAPER_PIPELINE_ENABLED="true", NEWSPAPER_SFTP_ENABLED="false",
        NEWSPAPER_RENDER_DPI="150", ENVIRONMENT="development",
        JWT_SECRET_KEY=hashlib.sha256(("api"+password).encode()).hexdigest(),
    )
    sys.path[:0] = [str(BACKEND / "src"), str(root / "py311")]
    os.chdir(BACKEND)


def worker(once, remote=False):
    from eureka.core.database import sync_db_context
    from eureka.newspaper.ocr.base import BaseOCREngine, NonRetryableOCRError, RemoteOCRPending
    from eureka.newspaper.tasks import (
        NewspaperOutboxDispatcher, process_newspaper_page_task, recover_newspaper_leases_task,
    )

    class NativeOnly(BaseOCREngine):
        def process_page(self, request):
            if remote:
                raise RemoteOCRPending()
            raise NonRetryableOCRError(
                "Native text unusable. OCR provider unavailable locally.", error_code="OCR_UNAVAILABLE"
            )

    def publish(job, task_id):
        queue.append((str(job.page_id), str(job.id)))
        return task_id

    recovery = 0
    while True:
        if time.monotonic() >= recovery:
            recover_newspaper_leases_task.run()
            recovery = time.monotonic() + 60
        queue = []
        with sync_db_context() as session:
            NewspaperOutboxDispatcher().dispatch_pending_jobs(session, publisher=publish, batch_size=1)
        if queue:
            print(process_newspaper_page_task.run(*queue[0], engine=NativeOnly()), flush=True)
        elif once:
            break
        else:
            time.sleep(3)


def issue(code):
    import pypdfium2 as pdfium
    name, filename, count = ISSUES[code]
    archive, = (Path.home() / "Downloads").glob("Newspaper dataset*.zip")
    with zipfile.ZipFile(archive) as z:
        entry, = [p for p in z.namelist() if p.endswith("/Mumbai_City/" + filename)]
        data = z.read(entry)
    with pdfium.PdfDocument(data) as doc:
        if len(doc) != count:
            raise ValueError("Unexpected issue length")
    return name, filename, data


def client():
    import httpx
    from eureka.api.auth import UserRole, create_access_token
    token = create_access_token("local-pilot", UserRole.DG_STATE_ADMIN)
    return httpx.Client(base_url=URL + "/api/v1/newspaper/", trust_env=False, timeout=90,
                        headers={"Authorization": "Bearer " + token})


def pull_loksatta(sample=None):
    """One-shot, pinned loopback feed. Only one in-memory PDF is readable."""
    import io
    import secrets
    import socket
    import stat
    import threading
    import paramiko as ssh
    from eureka.core.database import sync_db_context
    from eureka.core.config import get_settings
    from eureka.newspaper.sftp_adapter import (
        SFTPConnectionConfig, compute_host_key_sha256_fingerprint, poll_sftp_feed,
    )
    from eureka.newspaper.storage import LocalNewspaperStorage

    data = sample.read_bytes() if sample else issue("loksatta")[2]
    filename = ("loksatta__mumbai-city-phase6-test__2026-12-13.pdf" if sample
                else "loksatta__mumbai-city__2026-12-13.pdf")
    path = "/outbound/" + filename
    password = secrets.token_hex(24)
    key = ssh.RSAKey.generate(2048)
    modified = int(time.time()) - 60

    class Login(ssh.ServerInterface):
        def check_auth_password(self, username, supplied):
            if username == "pilot" and supplied == password:
                return ssh.AUTH_SUCCESSFUL
            return ssh.AUTH_FAILED

        def check_channel_request(self, kind, chanid):
            return ssh.OPEN_SUCCEEDED if kind == "session" else ssh.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED

    class Feed(ssh.SFTPServerInterface):
        def stat(self, target):
            if target not in (path, "/outbound"):
                return ssh.SFTP_NO_SUCH_FILE
            item = ssh.SFTPAttributes()
            item.filename = filename
            item.st_size = len(data)
            item.st_mode = (stat.S_IFREG | 0o444) if target == path else (stat.S_IFDIR | 0o555)
            item.st_mtime = item.st_atime = modified
            return item

        lstat = stat

        def list_folder(self, target):
            return [self.stat(path)] if target == "/outbound" else ssh.SFTP_NO_SUCH_FILE

        def open(self, target, flags, attr):
            if target != path or flags & (os.O_WRONLY | os.O_RDWR):
                return ssh.SFTP_PERMISSION_DENIED
            handle = ssh.SFTPHandle(flags)
            handle.readfile = io.BytesIO(data)
            return handle

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        listener.settimeout(15)

        def serve():
            with ssh.Transport(listener.accept()[0]) as server:
                server.add_server_key(key)
                server.set_subsystem_handler("sftp", ssh.SFTPServer, Feed)
                server.start_server(server=Login())
                server.join(120)

        threading.Thread(target=serve, daemon=True).start()
        cfg = get_settings().model_copy(update={"NEWSPAPER_SFTP_ENABLED": True})
        connection = SFTPConnectionConfig(
            host="127.0.0.1", port=listener.getsockname()[1], username="pilot", password=password,
            host_key_fingerprint=compute_host_key_sha256_fingerprint(key.asbytes()),
            max_files_per_poll=1,
        )
        with sync_db_context() as session:
            print(poll_sftp_feed(session, LocalNewspaperStorage.from_settings(cfg),
                                 config=connection, settings=cfg))


def main(action):
    if action == "web":
        import subprocess
        import secrets
        env = dict(os.environ)
        env.pop("DATABASE_URL")
        env.update(BACKEND_URL=URL, FASTAPI_JWT_SECRET=env.pop("JWT_SECRET_KEY"),
                   JWT_SECRET=secrets.token_hex(32), NEWSPAPER_DEV_AUTH_BRIDGE_ENABLED="true",
                   NEWSPAPER_INTEGRATION_ENABLED="true", NEXT_PUBLIC_NEWSPAPER_ENABLED="true")
        subprocess.run(["node", "node_modules/next/dist/bin/next", "dev", "--webpack",
                        "--hostname", "127.0.0.1", "--port", "3535"],
                       cwd=BACKEND.parent / "frontend/MCC", env=env, check=True)
    elif action == "migrate":
        from alembic import command
        from alembic.config import Config
        command.upgrade(Config("alembic.ini"), "head")
    elif action == "api":
        from fastapi import FastAPI
        import uvicorn
        from eureka.newspaper.api_router import router
        app = FastAPI()
        app.include_router(router)
        uvicorn.run(app, host="127.0.0.1", port=8535)
    elif action in ("worker", "drain", "remote-worker"):
        worker(action == "drain", remote=action == "remote-worker")
    elif action == "remote-coordinator":
        from newspaper_kaggle_coordinator import run
        owner = os.environ.get("EUREKA_KAGGLE_OWNER", "")
        if not owner:
            raise RuntimeError("Set EUREKA_KAGGLE_OWNER to the authenticated account")
        run(owner)
    elif action == "sftp":
        pull_loksatta()
    elif action == "sftp-test":
        pull_loksatta(pilot_root() / "phase6-test" / "loksatta-phase6-test.pdf")
    elif action in ISSUES:
        name, filename, data = issue(action)
        with client() as api:
            result = api.post("editions/upload", data=dict(
                publication_code=action, publication_name=name, edition_code="mumbai-city",
                publish_date="2026-12-13"), files={"file": (filename, data, "application/pdf")})
            print(result.status_code, result.text[:500])
            result.raise_for_status()
    elif action == "status":
        with client() as api:
            print(api.get("editions").text[:2500])
    else:
        raise ValueError(action)


if __name__ == "__main__":
    configure()
    main(sys.argv[1])
