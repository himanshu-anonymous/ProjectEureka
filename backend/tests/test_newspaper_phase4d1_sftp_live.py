"""Phase 4D.1 live loopback SSH2/SFTP transport verification suite (Paramiko).

Exercises `ParamikoSFTPTransport`, `SFTPPullAdapter`, and `poll_sftp_feed()` over real TCP
loopback (`127.0.0.1:0`) SSH2/SFTP connections using an in-process Paramiko server harness
(`ServerInterface` + `SFTPServerInterface`).

Environment isolation:
- When run inside `backend/.venv` (where `paramiko` is intentionally absent), this module skips
  cleanly via `pytest.importorskip("paramiko")`.
- Run all live transport tests inside the isolated worker venv:
  `%LOCALAPPDATA%\\eureka-newspaper-worker-test-venv`
- Never binds outside `127.0.0.1`, never contacts external hosts, and stores all ephemeral
  host/client keys and payloads strictly inside pytest `tmp_path`.
- The PG16 end-to-end test (`test_live_paramiko_sftp_to_pg16_acquisition_and_dedup`) is gated
  on `EUREKA_TEST_DB_URL` so the caller can execute it against disposable PostgreSQL 16 (port 5433).
"""

from __future__ import annotations

import errno
import io
import json
import os
import posixpath
import socket
import stat as stat_module
import threading
import time
import uuid
import zipfile
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

import pytest

paramiko = pytest.importorskip("paramiko")

from alembic import command
from alembic.config import Config
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from sqlalchemy import create_engine, func, select, text
from sqlalchemy.dialects.postgresql import JSONB, UUID as PG_UUID
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session

from eureka.core.config import Settings, get_settings
from eureka.core.db_resolution import get_sanitized_url, validate_strict_migration_target
from eureka.newspaper import (
    LocalNewspaperStorage,
    NewspaperAcquisitionService,
    NewspaperEdition,
    NewspaperEditionStatus,
    NewspaperJobOutbox,
    NewspaperPage,
    NewspaperPublication,
    compute_sha256_bytes,
)
from eureka.newspaper.sftp_adapter import (
    ParamikoSFTPTransport,
    SFTPConnectionConfig,
    SFTPConnectionError,
    SFTPHostKeyMismatchError,
    SFTPIncompleteUploadError,
    SFTPInvalidFileError,
    SFTPPullAdapter,
    compute_host_key_sha256_fingerprint,
    format_openssh_known_hosts_line,
    poll_sftp_feed,
)


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(_type: Any, _compiler: Any, **_kw: Any) -> str:
    return "JSON"


@compiles(PG_UUID, "sqlite")
def _compile_uuid_sqlite(_type: Any, _compiler: Any, **_kw: Any) -> str:
    return "CHAR(36)"


RAW_TEST_URL = os.getenv("EUREKA_TEST_DB_URL")

PNG_1X1 = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc`\xf8\xff\xff?"
    b"\x00\x05\xfe\x02\xfeA\x89\x18\xab\x00\x00\x00\x00IEND\xaeB`\x82"
)


# ---------------------------------------------------------------------------
# Ephemeral Key & Synthetic Package Helpers (strictly inside tmp_path)
# ---------------------------------------------------------------------------


def _generate_ed25519_keypair(key_path: Path, *, passphrase: Optional[str] = None) -> Any:
    """Generate an ephemeral Ed25519 OpenSSH keypair inside `tmp_path` and load via Paramiko."""
    priv = Ed25519PrivateKey.generate()
    enc = (
        serialization.BestAvailableEncryption(passphrase.encode("utf-8"))
        if passphrase
        else serialization.NoEncryption()
    )
    pem = priv.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.OpenSSH,
        encryption_algorithm=enc,
    )
    key_path.write_bytes(pem)
    return paramiko.Ed25519Key.from_private_key_file(str(key_path), password=passphrase)


def _generate_rsa_keypair(key_path: Path, *, bits: int = 2048, passphrase: Optional[str] = None) -> Any:
    """Generate an ephemeral RSA keypair inside `tmp_path` and load via Paramiko."""
    key = paramiko.RSAKey.generate(bits)
    key.write_private_key_file(str(key_path), password=passphrase)
    return paramiko.RSAKey.from_private_key_file(str(key_path), password=passphrase)


def _make_synthetic_pdf(page_count: int = 2, *, version: str = "1.7", seed: bytes = b"") -> bytes:
    leaf_objs = b"\n".join(
        f"{i + 3} 0 obj\n<< /Type /Page /Parent 2 0 R >>\nendobj".encode("ascii")
        for i in range(max(page_count, 1))
    )
    comment = b"% " + seed + b"\n" if seed else b""
    return (
        f"%PDF-{version}\n".encode("ascii")
        + comment
        + f"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n"
        f"2 0 obj\n<< /Type /Pages /Count {page_count} >>\nendobj\n".encode("ascii")
        + leaf_objs
        + b"\n%%EOF\n"
    )


def _make_zip(entries: List[Tuple[str, bytes]]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries:
            zf.writestr(name, data)
    return buf.getvalue()


def _write_remote_file(path: Path, payload: bytes, *, mtime: float) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    os.utime(path, (mtime, mtime))
    return path


def _make_sqlite_session() -> Session:
    engine = create_engine("sqlite:///:memory:")
    for table in (
        NewspaperPublication.__table__,
        NewspaperEdition.__table__,
        NewspaperPage.__table__,
        NewspaperJobOutbox.__table__,
    ):
        table.create(engine)
    return Session(engine)


def _make_enabled_settings(storage_root: Path, **overrides: Any) -> Settings:
    params: Dict[str, Any] = {
        "NEWSPAPER_PIPELINE_ENABLED": True,
        "NEWSPAPER_SFTP_ENABLED": True,
        "NEWSPAPER_STORAGE_ROOT": str(storage_root),
        "NEWSPAPER_SFTP_HOST": "127.0.0.1",
        "NEWSPAPER_SFTP_PORT": 2222,
        "NEWSPAPER_SFTP_USERNAME": "eureka_pull",
        "NEWSPAPER_SFTP_REMOTE_DIR": "/outbound",
        "NEWSPAPER_SFTP_MIN_FILE_STABILITY_SECONDS": 5.0,
        "NEWSPAPER_SFTP_MAX_FILES_PER_POLL": 10,
    }
    params.update(overrides)
    return Settings(**params)


def _hex_fingerprint(raw_key_bytes: bytes) -> str:
    import hashlib

    return f"SHA256:{hashlib.sha256(raw_key_bytes).hexdigest()}"


def _active_paramiko_transport_threads() -> List[threading.Thread]:
    """Return live Paramiko Transport threads to verify clean shutdown with zero leaks."""
    alive: List[threading.Thread] = []
    for thread in threading.enumerate():
        if not thread.is_alive():
            continue
        cls_mod = type(thread).__module__ or ""
        cls_name = type(thread).__name__
        if "paramiko" in cls_mod.lower() and cls_name == "Transport":
            alive.append(thread)
    return alive


@pytest.fixture(autouse=True)
def _reset_settings_cache():
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


# ---------------------------------------------------------------------------
# In-Process Loopback Paramiko SSH2/SFTP Test Server Harness
# ---------------------------------------------------------------------------


def _normalize_sftp_path(raw_path: str) -> str:
    if not raw_path:
        return "/"
    text_path = raw_path.replace("\\", "/")
    if not text_path.startswith("/"):
        text_path = "/" + text_path
    return posixpath.normpath(text_path)


def _path_has_traversal(raw_path: str) -> bool:
    parts = raw_path.replace("\\", "/").split("/")
    return any(p == ".." for p in parts)


@dataclass
class LoopbackSFTPState:
    """Thread-safe server-side telemetry and fault-injection controls."""

    root_dir: Path
    host_key: Any
    expected_username: str = "eureka_pull"
    expected_password: Optional[str] = "loopback-secret"
    expected_client_key_bytes: Optional[bytes] = None
    allowed_auth_methods: str = "password,publickey"

    # Fault/behavior toggles
    simulated_symlinks: Set[str] = field(default_factory=set)
    simulated_non_regular: Set[str] = field(default_factory=set)
    dynamic_stat_sequences: Dict[str, List[Tuple[int, float]]] = field(default_factory=dict)
    slow_banner_seconds: float = 0.0
    slow_read_seconds: float = 0.0
    truncate_read_bytes: Dict[str, int] = field(default_factory=dict)
    drop_socket_during_read_paths: Set[str] = field(default_factory=set)
    lie_larger_read_payloads: Dict[str, Tuple[int, bytes]] = field(default_factory=dict)
    mutate_after_open: Dict[str, Tuple[int, float]] = field(default_factory=dict)

    # Telemetry
    lock: threading.Lock = field(default_factory=threading.Lock)
    auth_attempts: List[Dict[str, Any]] = field(default_factory=list)
    open_flags: List[Tuple[str, int]] = field(default_factory=list)
    open_paths: List[str] = field(default_factory=list)
    write_ops: List[Tuple[str, str]] = field(default_factory=list)
    lstat_calls: List[str] = field(default_factory=list)
    stat_calls: List[str] = field(default_factory=list)
    listdir_calls: List[str] = field(default_factory=list)
    traversal_paths_seen: List[str] = field(default_factory=list)
    connections_accepted: int = 0
    connections_closed: int = 0
    _opened_mutated_paths: Set[str] = field(default_factory=set)

    def reset_telemetry(self) -> None:
        with self.lock:
            self.auth_attempts.clear()
            self.open_flags.clear()
            self.open_paths.clear()
            self.write_ops.clear()
            self.lstat_calls.clear()
            self.stat_calls.clear()
            self.listdir_calls.clear()
            self.traversal_paths_seen.clear()
            self._opened_mutated_paths.clear()

    def resolve_fs_path(self, remote_path: str) -> Tuple[str, Path]:
        if _path_has_traversal(remote_path):
            with self.lock:
                self.traversal_paths_seen.append(remote_path)
            raise PermissionError("Path traversal rejected by loopback test server.")
        norm = _normalize_sftp_path(remote_path)
        root_resolved = self.root_dir.resolve()
        rel = norm.lstrip("/")
        candidate = (root_resolved / rel) if rel else root_resolved
        resolved = candidate.resolve()
        if not (resolved == root_resolved or resolved.is_relative_to(root_resolved)):
            with self.lock:
                self.traversal_paths_seen.append(remote_path)
            raise PermissionError("Path escapes loopback test server root.")
        return norm, resolved

    def build_attr(
        self,
        remote_path: str,
        *,
        follow_symlinks: bool,
        advance_dynamic: bool,
        filename: Optional[str] = None,
    ) -> Any:
        norm, fs_path = self.resolve_fs_path(remote_path)
        st = os.lstat(fs_path)
        attr = paramiko.SFTPAttributes.from_stat(st)
        if filename is not None:
            attr.filename = filename

        with self.lock:
            is_sim_link = norm in self.simulated_symlinks
            is_sim_nonreg = norm in self.simulated_non_regular
            size_val = int(st.st_size)
            mtime_val = float(int(st.st_mtime))

            if norm in self.lie_larger_read_payloads:
                size_val = int(self.lie_larger_read_payloads[norm][0])

            if advance_dynamic and norm in self.dynamic_stat_sequences:
                seq = self.dynamic_stat_sequences[norm]
                if seq:
                    if len(seq) > 1:
                        size_val, mtime_val = seq.pop(0)
                    else:
                        size_val, mtime_val = seq[0]

            if norm in self._opened_mutated_paths and norm in self.mutate_after_open:
                delta_size, delta_mtime = self.mutate_after_open[norm]
                size_val += int(delta_size)
                mtime_val += float(delta_mtime)

        attr.st_size = int(size_val)
        attr.st_mtime = int(mtime_val)

        if is_sim_link and not follow_symlinks:
            attr.st_mode = stat_module.S_IFLNK | 0o777
        elif is_sim_link and follow_symlinks:
            attr.st_mode = stat_module.S_IFREG | 0o644
        elif is_sim_nonreg:
            attr.st_mode = stat_module.S_IFIFO | 0o644
        return attr


class _LoopbackSSHServer(paramiko.ServerInterface):
    def __init__(self, state: LoopbackSFTPState) -> None:
        self._state = state

    def check_channel_request(self, kind: str, chanid: int) -> int:
        if kind == "session":
            return paramiko.OPEN_SUCCEEDED
        return paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED

    def get_allowed_auths(self, username: str) -> str:
        return self._state.allowed_auth_methods

    def check_auth_none(self, username: str) -> int:
        with self._state.lock:
            self._state.auth_attempts.append(
                {"method": "none", "username": username, "key_fingerprint": None, "succeeded": False}
            )
        return paramiko.AUTH_FAILED

    def check_auth_password(self, username: str, password: str) -> int:
        ok = (
            self._state.expected_password is not None
            and username == self._state.expected_username
            and password == self._state.expected_password
        )
        with self._state.lock:
            self._state.auth_attempts.append(
                {"method": "password", "username": username, "key_fingerprint": None, "succeeded": ok}
            )
        return paramiko.AUTH_SUCCESSFUL if ok else paramiko.AUTH_FAILED

    def check_auth_publickey(self, username: str, key: Any) -> int:
        key_bytes = key.asbytes() if key is not None and hasattr(key, "asbytes") else b""
        fp = compute_host_key_sha256_fingerprint(key_bytes) if key_bytes else None
        ok = (
            self._state.expected_client_key_bytes is not None
            and username == self._state.expected_username
            and key_bytes == self._state.expected_client_key_bytes
        )
        with self._state.lock:
            self._state.auth_attempts.append(
                {"method": "publickey", "username": username, "key_fingerprint": fp, "succeeded": ok}
            )
        return paramiko.AUTH_SUCCESSFUL if ok else paramiko.AUTH_FAILED


class _LoopbackReadOnlySFTPHandle(paramiko.SFTPHandle):
    def __init__(
        self,
        flags: int,
        *,
        data: bytes,
        state: LoopbackSFTPState,
        remote_path: str,
        transport: Any,
        stop_event: threading.Event,
    ) -> None:
        super().__init__(flags)
        self._data = data
        self._state = state
        self._remote_path = remote_path
        self._transport = transport
        self._stop_event = stop_event
        self._dropped = False

    def read(self, offset: int, length: int) -> bytes:
        if self._state.slow_read_seconds > 0:
            self._stop_event.wait(self._state.slow_read_seconds)
            if self._stop_event.is_set():
                return b""

        with self._state.lock:
            should_drop = self._remote_path in self._state.drop_socket_during_read_paths

        if should_drop:
            if offset == 0:
                return self._data[: max(1, min(16, len(self._data)))]
            if not self._dropped:
                self._dropped = True
                try:
                    self._transport.close()
                except Exception:
                    pass
                return b""

        if offset >= len(self._data):
            return b""
        return self._data[offset : offset + length]


class _LoopbackSFTPServerInterface(paramiko.SFTPServerInterface):
    def __init__(self, server: _LoopbackSSHServer, *args: Any, **kwargs: Any) -> None:
        self._state: LoopbackSFTPState = kwargs.pop("state")
        self._transport: Any = kwargs.pop("transport")
        self._stop_event: threading.Event = kwargs.pop("stop_event")
        super().__init__(server, *args, **kwargs)

    def _os_err_to_sftp(self, exc: OSError) -> int:
        if isinstance(exc, FileNotFoundError):
            return paramiko.SFTP_NO_SUCH_FILE
        if isinstance(exc, PermissionError):
            return paramiko.SFTP_PERMISSION_DENIED
        if exc.errno == errno.ENOENT:
            return paramiko.SFTP_NO_SUCH_FILE
        if exc.errno == errno.EACCES:
            return paramiko.SFTP_PERMISSION_DENIED
        return paramiko.SFTP_FAILURE

    def list_folder(self, path: str) -> Any:
        try:
            norm, fs_dir = self._state.resolve_fs_path(path)
            with self._state.lock:
                self._state.listdir_calls.append(norm)
            if not fs_dir.is_dir():
                return paramiko.SFTP_NO_SUCH_FILE
            items: List[Any] = []
            for child in sorted(fs_dir.iterdir(), key=lambda p: p.name):
                child_remote = posixpath.join(norm, child.name)
                items.append(
                    self._state.build_attr(
                        child_remote,
                        follow_symlinks=False,
                        advance_dynamic=False,
                        filename=child.name,
                    )
                )
            return items
        except OSError as exc:
            return self._os_err_to_sftp(exc)

    def lstat(self, path: str) -> Any:
        try:
            norm, _ = self._state.resolve_fs_path(path)
            with self._state.lock:
                self._state.lstat_calls.append(norm)
            return self._state.build_attr(norm, follow_symlinks=False, advance_dynamic=True)
        except OSError as exc:
            return self._os_err_to_sftp(exc)

    def stat(self, path: str) -> Any:
        try:
            norm, _ = self._state.resolve_fs_path(path)
            with self._state.lock:
                self._state.stat_calls.append(norm)
            return self._state.build_attr(norm, follow_symlinks=True, advance_dynamic=True)
        except OSError as exc:
            return self._os_err_to_sftp(exc)

    def open(self, path: str, flags: int, attr: Any) -> Any:
        try:
            norm, fs_path = self._state.resolve_fs_path(path)
            with self._state.lock:
                self._state.open_flags.append((norm, flags))
                self._state.open_paths.append(norm)

            write_mask = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND
            if flags & write_mask:
                with self._state.lock:
                    self._state.write_ops.append(("open_write", norm))
                return paramiko.SFTP_PERMISSION_DENIED

            with self._state.lock:
                if norm in self._state.lie_larger_read_payloads:
                    data = self._state.lie_larger_read_payloads[norm][1]
                else:
                    data = fs_path.read_bytes()
                if norm in self._state.truncate_read_bytes:
                    data = data[: self._state.truncate_read_bytes[norm]]
                if norm in self._state.mutate_after_open:
                    self._state._opened_mutated_paths.add(norm)

            return _LoopbackReadOnlySFTPHandle(
                flags,
                data=data,
                state=self._state,
                remote_path=norm,
                transport=self._transport,
                stop_event=self._stop_event,
            )
        except OSError as exc:
            return self._os_err_to_sftp(exc)

    def remove(self, path: str) -> int:
        with self._state.lock:
            self._state.write_ops.append(("remove", path))
        return paramiko.SFTP_PERMISSION_DENIED

    def rename(self, oldpath: str, newpath: str) -> int:
        with self._state.lock:
            self._state.write_ops.append(("rename", f"{oldpath}->{newpath}"))
        return paramiko.SFTP_PERMISSION_DENIED

    def posix_rename(self, oldpath: str, newpath: str) -> int:
        with self._state.lock:
            self._state.write_ops.append(("posix_rename", f"{oldpath}->{newpath}"))
        return paramiko.SFTP_PERMISSION_DENIED

    def mkdir(self, path: str, attr: Any) -> int:
        with self._state.lock:
            self._state.write_ops.append(("mkdir", path))
        return paramiko.SFTP_PERMISSION_DENIED

    def rmdir(self, path: str) -> int:
        with self._state.lock:
            self._state.write_ops.append(("rmdir", path))
        return paramiko.SFTP_PERMISSION_DENIED

    def chattr(self, path: str, attr: Any) -> int:
        with self._state.lock:
            self._state.write_ops.append(("chattr", path))
        return paramiko.SFTP_PERMISSION_DENIED

    def symlink(self, target_path: str, path: str) -> int:
        with self._state.lock:
            self._state.write_ops.append(("symlink", f"{target_path}->{path}"))
        return paramiko.SFTP_PERMISSION_DENIED


class LoopbackSFTPServer:
    """Ephemeral loopback-only (127.0.0.1:0) Paramiko SSH2/SFTP test server."""

    def __init__(self, state: LoopbackSFTPState) -> None:
        self.state = state
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.bind(("127.0.0.1", 0))
        self._sock.listen(16)
        self._sock.settimeout(0.15)
        self.host, self.port = self._sock.getsockname()
        self._stop_event = threading.Event()
        self._active_transports: List[Any] = []
        self._threads: List[threading.Thread] = []
        self._lock = threading.Lock()
        self._accept_thread = threading.Thread(target=self._accept_loop, name="loopback-sftp-accept", daemon=True)

    def start(self) -> "LoopbackSFTPServer":
        self._accept_thread.start()
        return self

    def __enter__(self) -> "LoopbackSFTPServer":
        return self.start()

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.stop()

    def _accept_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                conn, _addr = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break

            with self.state.lock:
                self.state.connections_accepted += 1

            t = threading.Thread(
                target=self._handle_client,
                args=(conn,),
                name="loopback-sftp-conn",
                daemon=True,
            )
            with self._lock:
                self._threads.append(t)
            t.start()

    def _handle_client(self, conn: socket.socket) -> None:
        transport: Optional[Any] = None
        try:
            if self.state.slow_banner_seconds > 0:
                self._stop_event.wait(self.state.slow_banner_seconds)
                if self._stop_event.is_set():
                    return

            transport = paramiko.Transport(conn)
            transport.add_server_key(self.state.host_key)
            with self._lock:
                self._active_transports.append(transport)

            transport.set_subsystem_handler(
                "sftp",
                paramiko.SFTPServer,
                _LoopbackSFTPServerInterface,
                state=self.state,
                transport=transport,
                stop_event=self._stop_event,
            )
            ssh_server = _LoopbackSSHServer(self.state)
            try:
                transport.start_server(server=ssh_server)
            except Exception:
                return

            while transport.is_active() and not self._stop_event.is_set():
                self._stop_event.wait(0.05)
        finally:
            if transport is not None:
                try:
                    transport.close()
                except Exception:
                    pass
                try:
                    transport.join(timeout=2.0)
                except Exception:
                    pass
            try:
                conn.close()
            except Exception:
                pass
            with self.state.lock:
                self.state.connections_closed += 1

    def wait_all_closed(self, timeout: float = 3.0) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with self.state.lock:
                if self.state.connections_closed >= self.state.connections_accepted:
                    return True
            time.sleep(0.02)
        return False

    def stop(self) -> None:
        self._stop_event.set()
        try:
            self._sock.close()
        except Exception:
            pass
        with self._lock:
            transports = list(self._active_transports)
            threads = list(self._threads)
        for tr in transports:
            try:
                tr.close()
            except Exception:
                pass
        self._accept_thread.join(timeout=3.0)
        for t in threads:
            t.join(timeout=3.0)

    def assert_strictly_read_only(self) -> None:
        write_mask = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND
        with self.state.lock:
            assert self.state.write_ops == [], f"Unexpected mutating SFTP ops: {self.state.write_ops}"
            for path, flags in self.state.open_flags:
                assert (flags & write_mask) == 0, f"Non-read-only open flags {flags:#x} for {path}"


def _write_known_hosts(path: Path, host: str, port: int, keys: Sequence[Any]) -> Path:
    lines = [
        format_openssh_known_hosts_line(host, port, k.asbytes(), key_type=k.get_name())
        for k in keys
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def _make_live_config(
    server: LoopbackSFTPServer,
    *,
    username: str = "eureka_pull",
    password: Optional[str] = "loopback-secret",
    private_key_path: Optional[str] = None,
    private_key_passphrase: Optional[str] = None,
    known_hosts_path: Optional[str] = None,
    host_key_fingerprint: Optional[str] = None,
    remote_dir: str = "/outbound",
    connect_timeout_seconds: float = 5.0,
    operation_timeout_seconds: float = 10.0,
    min_file_stability_seconds: float = 5.0,
    stability_recheck_delay_seconds: float = 0.05,
    max_files_per_poll: int = 10,
    max_file_bytes: int = 10 * 1024 * 1024,
) -> SFTPConnectionConfig:
    return SFTPConnectionConfig(
        host=server.host,
        port=server.port,
        username=username,
        password=password,
        private_key_path=private_key_path,
        private_key_passphrase=private_key_passphrase,
        known_hosts_path=known_hosts_path,
        host_key_fingerprint=host_key_fingerprint,
        remote_dir=remote_dir,
        connect_timeout_seconds=connect_timeout_seconds,
        operation_timeout_seconds=operation_timeout_seconds,
        min_file_stability_seconds=min_file_stability_seconds,
        stability_recheck_delay_seconds=stability_recheck_delay_seconds,
        max_files_per_poll=max_files_per_poll,
        max_file_bytes=max_file_bytes,
    )


# ---------------------------------------------------------------------------
# 1. Valid End-to-End Live SSH2/SFTP Acquisition (Password + Public Key, Ed25519 + RSA)
# ---------------------------------------------------------------------------


def test_live_paramiko_password_and_pubkey_pdf_manifest_and_sha256_sidecar(tmp_path: Path) -> None:
    sftp_root = tmp_path / "sftp_root"
    outbound = sftp_root / "outbound"
    storage = LocalNewspaperStorage(tmp_path / "private_assets")
    settings = _make_enabled_settings(storage.root_dir)
    service = NewspaperAcquisitionService(settings=settings)

    ed_host_key = _generate_ed25519_keypair(tmp_path / "server_ed25519")
    rsa_host_key = _generate_rsa_keypair(tmp_path / "server_rsa")
    client_key_path = tmp_path / "client_ed25519"
    client_key = _generate_ed25519_keypair(client_key_path, passphrase="key-passphrase-123")

    poll_now = datetime(2026, 12, 19, 10, 0, 0, tzinfo=timezone.utc)
    stable_mtime = (poll_now - timedelta(seconds=60)).timestamp()

    pdf_a = _make_synthetic_pdf(page_count=3, seed=b"live-manifest")
    pdf_a_sha = compute_sha256_bytes(pdf_a)
    _write_remote_file(outbound / "drop_alpha.pdf", pdf_a, mtime=stable_mtime)
    _write_remote_file(
        outbound / "drop_alpha.pdf.manifest.json",
        json.dumps(
            {
                "publication_code": "loksatta",
                "publication_name": "Loksatta Live",
                "edition_code": "mumbai-live",
                "publish_date": "2026-12-19",
                "sha256": pdf_a_sha,
                "source_reference": "live-batch-01",
                "metadata": {"transport_check": "ed25519_known_hosts_pubkey"},
            }
        ).encode("utf-8"),
        mtime=stable_mtime,
    )

    pdf_b = _make_synthetic_pdf(page_count=2, seed=b"live-sha-sidecar")
    pdf_b_sha = compute_sha256_bytes(pdf_b)
    _write_remote_file(outbound / "sakal__pune-live__2026-12-19.pdf", pdf_b, mtime=stable_mtime)
    _write_remote_file(
        outbound / "sakal__pune-live__2026-12-19.pdf.sha256",
        f"{pdf_b_sha}  sakal__pune-live__2026-12-19.pdf\n".encode("utf-8"),
        mtime=stable_mtime,
    )

    zip_c = _make_zip([("page_1.png", PNG_1X1), ("page_2.png", PNG_1X1)])
    _write_remote_file(outbound / "lokmat__nagpur-live__2026-12-19.zip", zip_c, mtime=stable_mtime)

    # Phase A: Ed25519 host key verified via known_hosts + encrypted Ed25519 client public key auth
    state_ed = LoopbackSFTPState(
        root_dir=sftp_root,
        host_key=ed_host_key,
        expected_password=None,
        expected_client_key_bytes=client_key.asbytes(),
        allowed_auth_methods="publickey",
    )
    with LoopbackSFTPServer(state_ed) as server:
        kh_path = _write_known_hosts(tmp_path / "kh_ed", server.host, server.port, [ed_host_key])
        cfg = _make_live_config(
            server,
            password=None,
            private_key_path=str(client_key_path),
            private_key_passphrase="key-passphrase-123",
            known_hosts_path=str(kh_path),
            host_key_fingerprint=compute_host_key_sha256_fingerprint(ed_host_key.asbytes()),
        )
        with _make_sqlite_session() as session:
            summary = poll_sftp_feed(
                session,
                storage,
                config=cfg,
                acquisition_service=service,
                transport=ParamikoSFTPTransport(cfg),
                settings=settings,
                now=poll_now,
            )
            session.commit()

            assert summary.status == "ok"
            assert summary.acquired_count == 3
            assert summary.failed_count == 0
            assert summary.skipped_incomplete_count == 0

            editions = {
                e.edition_code: e for e in session.execute(select(NewspaperEdition)).scalars().all()
            }
            assert set(editions.keys()) == {"mumbai-live", "pune-live", "nagpur-live"}

            ed_a = editions["mumbai-live"]
            assert ed_a.source_type == "sftp_pull"
            assert ed_a.source_reference == f"sftp://{server.host}:{server.port}/outbound/drop_alpha.pdf"
            assert ed_a.metadata_json["host_key_verified"] is True
            assert ed_a.metadata_json["manifest_used"] is True
            assert ed_a.metadata_json["manifest_source_reference"] == "live-batch-01"
            assert storage.read_bytes(ed_a.original_asset_key, expected_sha256=pdf_a_sha) == pdf_a

            ed_b = editions["pune-live"]
            assert ed_b.metadata_json["sha256_sidecar_used"] is True
            assert ed_b.metadata_json["manifest_used"] is False
            assert storage.read_bytes(ed_b.original_asset_key, expected_sha256=pdf_b_sha) == pdf_b

            assert session.execute(select(func.count(NewspaperJobOutbox.id))).scalar_one() == 7

        assert server.wait_all_closed()
        server.assert_strictly_read_only()
        assert len(state_ed.auth_attempts) == 1
        assert state_ed.auth_attempts[0]["method"] == "publickey"
        assert state_ed.auth_attempts[0]["succeeded"] is True

    # Phase B: RSA host key verified via pinned SHA-256 hex fingerprint only + password auth
    state_rsa = LoopbackSFTPState(
        root_dir=sftp_root,
        host_key=rsa_host_key,
        expected_password="loopback-secret",
        allowed_auth_methods="password",
    )
    with LoopbackSFTPServer(state_rsa) as server:
        cfg_rsa = _make_live_config(
            server,
            password="loopback-secret",
            known_hosts_path=None,
            host_key_fingerprint=_hex_fingerprint(rsa_host_key.asbytes()),
        )
        with ParamikoSFTPTransport(cfg_rsa) as tr:
            assert tr.host_key_verified is True
            data = tr.read_bytes("/outbound/sakal__pune-live__2026-12-19.pdf", max_bytes=1024 * 1024)
            assert data == pdf_b
        assert server.wait_all_closed()
        server.assert_strictly_read_only()
        assert state_rsa.auth_attempts[-1]["method"] == "password"
        assert state_rsa.auth_attempts[-1]["succeeded"] is True


# ---------------------------------------------------------------------------
# 2-5. Host-Key Verification (All Paths Must Fail BEFORE Sending Credentials)
# ---------------------------------------------------------------------------


def test_live_paramiko_wrong_host_key_in_known_hosts_blocks_before_auth(tmp_path: Path) -> None:
    sftp_root = tmp_path / "sftp_root"
    (sftp_root / "outbound").mkdir(parents=True)
    good_key = _generate_ed25519_keypair(tmp_path / "good_host")
    rogue_key = _generate_ed25519_keypair(tmp_path / "rogue_host")

    state = LoopbackSFTPState(root_dir=sftp_root, host_key=rogue_key)
    with LoopbackSFTPServer(state) as server:
        kh_path = _write_known_hosts(tmp_path / "known_hosts", server.host, server.port, [good_key])
        cfg = _make_live_config(server, known_hosts_path=str(kh_path), host_key_fingerprint=None)
        tr = ParamikoSFTPTransport(cfg)
        with pytest.raises(SFTPHostKeyMismatchError) as exc:
            tr.connect()
        assert exc.value.error_code == "SFTP_HOST_KEY_MISMATCH"
        assert tr.is_connected is False
        assert tr.host_key_verified is False
        assert server.wait_all_closed()
        assert state.auth_attempts == [], f"Credentials sent on wrong host key: {state.auth_attempts}"


def test_live_paramiko_unknown_host_key_rejected_before_auth(tmp_path: Path) -> None:
    sftp_root = tmp_path / "sftp_root"
    (sftp_root / "outbound").mkdir(parents=True)
    host_key = _generate_ed25519_keypair(tmp_path / "host")

    state = LoopbackSFTPState(root_dir=sftp_root, host_key=host_key)
    with LoopbackSFTPServer(state) as server:
        # Empty known_hosts
        empty_kh = tmp_path / "empty_known_hosts"
        empty_kh.write_text("", encoding="utf-8")
        cfg_empty = _make_live_config(server, known_hosts_path=str(empty_kh), host_key_fingerprint=None)
        with pytest.raises(SFTPHostKeyMismatchError) as exc1:
            ParamikoSFTPTransport(cfg_empty).connect()
        assert exc1.value.error_code == "SFTP_HOST_KEY_UNKNOWN"

        # known_hosts with valid key but WRONG port
        wrong_port_kh = _write_known_hosts(tmp_path / "wrong_port_kh", server.host, server.port + 1, [host_key])
        cfg_wrong_port = _make_live_config(server, known_hosts_path=str(wrong_port_kh), host_key_fingerprint=None)
        with pytest.raises(SFTPHostKeyMismatchError) as exc2:
            ParamikoSFTPTransport(cfg_wrong_port).connect()
        assert exc2.value.error_code == "SFTP_HOST_KEY_UNKNOWN"

        assert server.wait_all_closed()
        assert state.auth_attempts == [], f"Credentials sent to unknown host: {state.auth_attempts}"


def test_live_paramiko_pinned_fingerprint_only_match_and_mismatch_before_auth(tmp_path: Path) -> None:
    sftp_root = tmp_path / "sftp_root"
    (sftp_root / "outbound").mkdir(parents=True)
    good_key = _generate_ed25519_keypair(tmp_path / "good_host")
    rogue_key = _generate_ed25519_keypair(tmp_path / "rogue_host")

    state = LoopbackSFTPState(root_dir=sftp_root, host_key=good_key)
    with LoopbackSFTPServer(state) as server:
        # Mismatch -> rejected BEFORE auth
        bad_cfg = _make_live_config(
            server,
            known_hosts_path=None,
            host_key_fingerprint=compute_host_key_sha256_fingerprint(rogue_key.asbytes()),
        )
        with pytest.raises(SFTPHostKeyMismatchError) as exc:
            ParamikoSFTPTransport(bad_cfg).connect()
        assert exc.value.error_code == "SFTP_HOST_KEY_MISMATCH"
        assert server.wait_all_closed()
        assert state.auth_attempts == [], f"Credentials sent on fingerprint mismatch: {state.auth_attempts}"

        # Match -> succeeds
        ok_cfg = _make_live_config(
            server,
            known_hosts_path=None,
            host_key_fingerprint=compute_host_key_sha256_fingerprint(good_key.asbytes()),
        )
        with ParamikoSFTPTransport(ok_cfg) as tr:
            assert tr.host_key_verified is True
        assert server.wait_all_closed()


def test_live_paramiko_dual_known_hosts_and_fingerprint_mismatch_blocks_before_auth(tmp_path: Path) -> None:
    """CRITICAL: If known_hosts matches a stale/spoofed server key while pinned fingerprint does NOT,
    ZERO password or public-key auth credentials may be transmitted to the server."""
    sftp_root = tmp_path / "sftp_root"
    (sftp_root / "outbound").mkdir(parents=True)
    expected_key = _generate_ed25519_keypair(tmp_path / "expected_host")
    stale_rogue_key = _generate_ed25519_keypair(tmp_path / "stale_rogue_host")
    rsa_expected_key = _generate_rsa_keypair(tmp_path / "expected_rsa_host")
    client_key_path = tmp_path / "client_key"
    client_key = _generate_ed25519_keypair(client_key_path)

    state = LoopbackSFTPState(
        root_dir=sftp_root,
        host_key=stale_rogue_key,
        expected_password="top-secret-password",
        expected_client_key_bytes=client_key.asbytes(),
    )
    with LoopbackSFTPServer(state) as server:
        # known_hosts trusts stale_rogue_key, but fingerprint pins expected_key
        kh_stale = _write_known_hosts(tmp_path / "kh_stale", server.host, server.port, [stale_rogue_key])
        expected_fp = compute_host_key_sha256_fingerprint(expected_key.asbytes())

        # Password auth dual mismatch
        cfg_pw = _make_live_config(
            server,
            password="top-secret-password",
            known_hosts_path=str(kh_stale),
            host_key_fingerprint=expected_fp,
        )
        with pytest.raises(SFTPHostKeyMismatchError) as exc_pw:
            ParamikoSFTPTransport(cfg_pw).connect()
        assert exc_pw.value.error_code == "SFTP_HOST_KEY_MISMATCH"
        assert state.auth_attempts == [], (
            f"Password credentials leaked before pinned fingerprint verification: {state.auth_attempts}"
        )

        # Public-key auth dual mismatch
        cfg_pk = _make_live_config(
            server,
            password=None,
            private_key_path=str(client_key_path),
            known_hosts_path=str(kh_stale),
            host_key_fingerprint=expected_fp,
        )
        with pytest.raises(SFTPHostKeyMismatchError) as exc_pk:
            ParamikoSFTPTransport(cfg_pk).connect()
        assert exc_pk.value.error_code == "SFTP_HOST_KEY_MISMATCH"
        assert state.auth_attempts == [], (
            f"Public-key credentials leaked before pinned fingerprint verification: {state.auth_attempts}"
        )

        # Mixed known_hosts containing BOTH stale Ed25519 key (presented by server) and pinned RSA key
        # MUST reject the stale Ed25519 key BEFORE auth!
        kh_mixed = _write_known_hosts(
            tmp_path / "kh_mixed",
            server.host,
            server.port,
            [stale_rogue_key, rsa_expected_key],
        )
        cfg_mixed = _make_live_config(
            server,
            password="top-secret-password",
            known_hosts_path=str(kh_mixed),
            host_key_fingerprint=compute_host_key_sha256_fingerprint(rsa_expected_key.asbytes()),
        )
        with pytest.raises(SFTPHostKeyMismatchError) as exc_mixed:
            ParamikoSFTPTransport(cfg_mixed).connect()
        assert exc_mixed.value.error_code == "SFTP_HOST_KEY_MISMATCH"
        assert state.auth_attempts == [], (
            f"Credentials leaked via stale co-resident known_hosts key: {state.auth_attempts}"
        )

        # Host absent from known_hosts while fingerprint matches MUST still fail closed (AND semantics)
        empty_kh = tmp_path / "empty_kh"
        empty_kh.write_text("", encoding="utf-8")
        cfg_missing_kh = _make_live_config(
            server,
            password="top-secret-password",
            known_hosts_path=str(empty_kh),
            host_key_fingerprint=compute_host_key_sha256_fingerprint(stale_rogue_key.asbytes()),
        )
        with pytest.raises(SFTPHostKeyMismatchError) as exc_miss:
            ParamikoSFTPTransport(cfg_missing_kh).connect()
        assert exc_miss.value.error_code == "SFTP_HOST_KEY_UNKNOWN"
        assert state.auth_attempts == []

        # @revoked key present alongside active entry MUST fail closed before auth (Paramiko ignores @revoked)
        active_line = format_openssh_known_hosts_line(
            server.host,
            server.port,
            stale_rogue_key.asbytes(),
            key_type=stale_rogue_key.get_name(),
        )
        kh_revoked = tmp_path / "kh_revoked"
        kh_revoked.write_text(f"{active_line}\n@revoked {active_line}\n", encoding="utf-8")
        cfg_revoked = _make_live_config(
            server,
            password="top-secret-password",
            known_hosts_path=str(kh_revoked),
            host_key_fingerprint=compute_host_key_sha256_fingerprint(stale_rogue_key.asbytes()),
        )
        with pytest.raises(SFTPHostKeyMismatchError) as exc_rev:
            ParamikoSFTPTransport(cfg_revoked).connect()
        assert exc_rev.value.error_code == "SFTP_HOST_KEY_REVOKED"
        assert state.auth_attempts == []

        assert server.wait_all_closed()


# ---------------------------------------------------------------------------
# 6 & 7. Auth Rejection & Zero Agent / Discovered `~/.ssh` Key Leakage
# ---------------------------------------------------------------------------


def test_live_paramiko_auth_rejection_password_and_public_key(tmp_path: Path) -> None:
    sftp_root = tmp_path / "sftp_root"
    (sftp_root / "outbound").mkdir(parents=True)
    host_key = _generate_ed25519_keypair(tmp_path / "host")
    good_client_key = _generate_ed25519_keypair(tmp_path / "good_client")
    wrong_client_path = tmp_path / "wrong_client"
    _generate_ed25519_keypair(wrong_client_path)

    state = LoopbackSFTPState(
        root_dir=sftp_root,
        host_key=host_key,
        expected_password="correct-password",
        expected_client_key_bytes=good_client_key.asbytes(),
    )
    with LoopbackSFTPServer(state) as server:
        fp = compute_host_key_sha256_fingerprint(host_key.asbytes())

        # Wrong password
        cfg_bad_pw = _make_live_config(server, password="wrong-password", host_key_fingerprint=fp)
        with pytest.raises(SFTPConnectionError) as exc_pw:
            ParamikoSFTPTransport(cfg_bad_pw).connect()
        assert exc_pw.value.error_code == "SFTP_AUTH_FAILED"

        # Wrong public key
        cfg_bad_pk = _make_live_config(
            server,
            password=None,
            private_key_path=str(wrong_client_path),
            host_key_fingerprint=fp,
        )
        with pytest.raises(SFTPConnectionError) as exc_pk:
            ParamikoSFTPTransport(cfg_bad_pk).connect()
        assert exc_pk.value.error_code == "SFTP_AUTH_FAILED"

        assert server.wait_all_closed()
        methods = [a["method"] for a in state.auth_attempts]
        assert "password" in methods
        assert "publickey" in methods
        assert all(a["succeeded"] is False for a in state.auth_attempts)


def test_live_paramiko_no_agent_and_no_discovered_ssh_keys_sent(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify `allow_agent=False` and `look_for_keys=False` against a decoy `~/.ssh` and spy Agent."""
    sftp_root = tmp_path / "sftp_root"
    (sftp_root / "outbound").mkdir(parents=True)
    host_key = _generate_ed25519_keypair(tmp_path / "host")

    # Create decoy ~/.ssh containing the VALID client key inside tmp_path (never touch real ~/.ssh)
    decoy_home = tmp_path / "decoy_home"
    decoy_ssh = decoy_home / ".ssh"
    decoy_ssh.mkdir(parents=True)
    decoy_valid_key = _generate_ed25519_keypair(decoy_ssh / "id_ed25519")

    agent_called = False

    class _SpyAgent:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            nonlocal agent_called
            agent_called = True

        def get_keys(self) -> Tuple[Any, ...]:
            nonlocal agent_called
            agent_called = True
            return (decoy_valid_key,)

        def close(self) -> None:
            return None

    orig_expanduser = os.path.expanduser

    def _fake_expanduser(p: Any) -> str:
        s = str(p)
        if s.startswith("~"):
            return str(decoy_home) + s[1:]
        return orig_expanduser(s)

    monkeypatch.setattr(paramiko, "Agent", _SpyAgent)
    monkeypatch.setattr(os.path, "expanduser", _fake_expanduser)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: decoy_home))

    # Even though decoy ~/.ssh/id_ed25519 AND spy Agent both hold the VALID client key,
    # connecting with a wrong password must NOT consult Agent or offer the decoy key!
    state = LoopbackSFTPState(
        root_dir=sftp_root,
        host_key=host_key,
        expected_password="different-password",
        expected_client_key_bytes=decoy_valid_key.asbytes(),
    )
    decoy_fp = compute_host_key_sha256_fingerprint(decoy_valid_key.asbytes())
    with LoopbackSFTPServer(state) as server:
        cfg = _make_live_config(
            server,
            password="wrong-password",
            host_key_fingerprint=compute_host_key_sha256_fingerprint(host_key.asbytes()),
        )
        with pytest.raises(SFTPConnectionError) as exc:
            ParamikoSFTPTransport(cfg).connect()
        assert exc.value.error_code == "SFTP_AUTH_FAILED"
        assert server.wait_all_closed()

    assert agent_called is False, "ParamikoSFTPTransport consulted SSH agent despite allow_agent=False"
    offered_fps = [a["key_fingerprint"] for a in state.auth_attempts if a["method"] == "publickey"]
    assert decoy_fp not in offered_fps, f"Decoy ~/.ssh key leaked to server: {state.auth_attempts}"


# ---------------------------------------------------------------------------
# 8. Symlinks (`lstat`), Non-Regular Files & Traversal Path Rejection
# ---------------------------------------------------------------------------


def test_live_paramiko_symlink_non_regular_and_traversal_rejected(tmp_path: Path) -> None:
    sftp_root = tmp_path / "sftp_root"
    outbound = sftp_root / "outbound"
    host_key = _generate_ed25519_keypair(tmp_path / "host")

    poll_now = datetime(2026, 12, 19, 11, 0, 0, tzinfo=timezone.utc)
    old_mtime = (poll_now - timedelta(seconds=60)).timestamp()
    good_pdf = _make_synthetic_pdf(page_count=1)
    _write_remote_file(outbound / "puba__link__2026-12-19.pdf", good_pdf, mtime=old_mtime)
    _write_remote_file(outbound / "pubb__fifo__2026-12-19.pdf", good_pdf, mtime=old_mtime)
    _write_remote_file(outbound / "loksatta__good__2026-12-19.pdf", good_pdf, mtime=old_mtime)

    state = LoopbackSFTPState(
        root_dir=sftp_root,
        host_key=host_key,
        simulated_symlinks={"/outbound/puba__link__2026-12-19.pdf"},
        simulated_non_regular={"/outbound/pubb__fifo__2026-12-19.pdf"},
    )
    with LoopbackSFTPServer(state) as server:
        cfg = _make_live_config(
            server,
            host_key_fingerprint=compute_host_key_sha256_fingerprint(host_key.asbytes()),
        )
        with ParamikoSFTPTransport(cfg) as tr:
            entries = {e.filename: e for e in tr.list_entries("/outbound")}
            assert entries["puba__link__2026-12-19.pdf"].is_symlink is True
            assert entries["puba__link__2026-12-19.pdf"].is_regular_file is False
            assert entries["pubb__fifo__2026-12-19.pdf"].is_regular_file is False
            assert entries["loksatta__good__2026-12-19.pdf"].is_regular_file is True

            with pytest.raises(SFTPInvalidFileError) as exc_sym:
                tr.read_bytes("/outbound/puba__link__2026-12-19.pdf", max_bytes=1024 * 1024)
            assert exc_sym.value.error_code == "SFTP_SYMLINK_REJECTED"

            with pytest.raises(SFTPInvalidFileError) as exc_fifo:
                tr.read_bytes("/outbound/pubb__fifo__2026-12-19.pdf", max_bytes=1024 * 1024)
            assert exc_fifo.value.error_code == "SFTP_NON_REGULAR_FILE"

            # Traversal & unsafe paths must be rejected client-side without hitting server
            for bad_path in ("../secret.pdf", "/outbound/../secret.pdf", "/outbound\\x.pdf", "/outbound/a\x00b.pdf"):
                with pytest.raises(SFTPInvalidFileError) as exc_path:
                    tr.read_bytes(bad_path, max_bytes=1024 * 1024)
                assert exc_path.value.error_code == "SFTP_UNSAFE_PATH"

            # Ensure lstat was used and stat() was never called on the symlink
            assert "/outbound/puba__link__2026-12-19.pdf" in state.lstat_calls
            assert state.stat_calls == []
            assert "/outbound/puba__link__2026-12-19.pdf" not in state.open_paths
            assert "/outbound/pubb__fifo__2026-12-19.pdf" not in state.open_paths
            assert state.traversal_paths_seen == []

        assert server.wait_all_closed()
        server.assert_strictly_read_only()


# ---------------------------------------------------------------------------
# 9. Incomplete Uploads Live (`.part`, 0-byte, young, unstable, truncated, post-stat change)
# ---------------------------------------------------------------------------


def test_live_paramiko_incomplete_uploads_skipped_live(tmp_path: Path) -> None:
    sftp_root = tmp_path / "sftp_root"
    outbound = sftp_root / "outbound"
    storage = LocalNewspaperStorage(tmp_path / "private_assets")
    settings = _make_enabled_settings(storage.root_dir)
    service = NewspaperAcquisitionService(settings=settings)
    host_key = _generate_ed25519_keypair(tmp_path / "host")

    poll_now = datetime(2026, 12, 19, 12, 0, 0, tzinfo=timezone.utc)
    old_mtime = float(int((poll_now - timedelta(seconds=60)).timestamp()))
    recent_mtime = float(int((poll_now - timedelta(seconds=2)).timestamp()))
    good_pdf = _make_synthetic_pdf(page_count=1)

    _write_remote_file(outbound / "sakal__part__2026-12-19.pdf.part", good_pdf, mtime=old_mtime)
    _write_remote_file(outbound / "sakal__empty__2026-12-19.pdf", b"", mtime=old_mtime)
    _write_remote_file(outbound / "sakal__recent__2026-12-19.pdf", good_pdf, mtime=recent_mtime)
    _write_remote_file(outbound / "sakal__growing__2026-12-19.pdf", good_pdf, mtime=old_mtime)
    _write_remote_file(outbound / "sakal__truncated__2026-12-19.pdf", good_pdf, mtime=old_mtime)
    _write_remote_file(outbound / "sakal__postmut__2026-12-19.pdf", good_pdf, mtime=old_mtime)
    _write_remote_file(outbound / "loksatta__stable__2026-12-19.pdf", good_pdf, mtime=old_mtime)

    state = LoopbackSFTPState(
        root_dir=sftp_root,
        host_key=host_key,
        dynamic_stat_sequences={
            "/outbound/sakal__growing__2026-12-19.pdf": [
                (len(good_pdf), old_mtime),
                (len(good_pdf) + 128, old_mtime + 1.0),
            ],
        },
        truncate_read_bytes={"/outbound/sakal__truncated__2026-12-19.pdf": 16},
        mutate_after_open={"/outbound/sakal__postmut__2026-12-19.pdf": (0, 1.0)},
    )
    with LoopbackSFTPServer(state) as server:
        cfg = _make_live_config(
            server,
            host_key_fingerprint=compute_host_key_sha256_fingerprint(host_key.asbytes()),
            min_file_stability_seconds=10.0,
            stability_recheck_delay_seconds=0.05,
        )
        with _make_sqlite_session() as session:
            summary = poll_sftp_feed(
                session,
                storage,
                config=cfg,
                acquisition_service=service,
                transport=ParamikoSFTPTransport(cfg),
                settings=settings,
                now=poll_now,
            )
            session.commit()

        assert summary.status == "ok"
        assert summary.acquired_count == 1
        assert summary.skipped_incomplete_count == 6
        assert summary.failed_count == 0
        codes = {o.filename: o.error_code for o in summary.outcomes}
        assert codes["sakal__part__2026-12-19.pdf.part"] == "SFTP_INCOMPLETE_MARKER"
        assert codes["sakal__empty__2026-12-19.pdf"] == "SFTP_ZERO_BYTE_FILE"
        assert codes["sakal__recent__2026-12-19.pdf"] == "SFTP_FILE_TOO_RECENT"
        assert codes["sakal__growing__2026-12-19.pdf"] == "SFTP_FILE_UNSTABLE"
        assert codes["sakal__truncated__2026-12-19.pdf"] == "SFTP_SIZE_CHANGED_DURING_READ"
        assert codes["sakal__postmut__2026-12-19.pdf"] == "SFTP_SIZE_CHANGED_DURING_READ"
        assert "/outbound/sakal__part__2026-12-19.pdf.part" not in state.open_paths
        assert server.wait_all_closed()
        server.assert_strictly_read_only()


# ---------------------------------------------------------------------------
# 10. Oversized File & Streaming Byte Cap Enforced Live
# ---------------------------------------------------------------------------


def test_live_paramiko_oversized_file_and_streaming_cap_enforced(tmp_path: Path) -> None:
    sftp_root = tmp_path / "sftp_root"
    outbound = sftp_root / "outbound"
    host_key = _generate_ed25519_keypair(tmp_path / "host")

    poll_now = datetime(2026, 12, 19, 13, 0, 0, tzinfo=timezone.utc)
    old_mtime = float(int((poll_now - timedelta(seconds=60)).timestamp()))
    big_pdf = _make_synthetic_pdf(page_count=1, seed=b"A" * 5000)
    deceptive_path = outbound / "deceptive.pdf"
    _write_remote_file(outbound / "honest_big.pdf", big_pdf, mtime=old_mtime)
    _write_remote_file(deceptive_path, b"placeholder", mtime=old_mtime)

    state = LoopbackSFTPState(
        root_dir=sftp_root,
        host_key=host_key,
        # Server reports st_size=128 (<= max_bytes=1024), yet streams 70 KiB!
        lie_larger_read_payloads={"/outbound/deceptive.pdf": (128, b"X" * 70000)},
    )
    with LoopbackSFTPServer(state) as server:
        cfg = _make_live_config(
            server,
            host_key_fingerprint=compute_host_key_sha256_fingerprint(host_key.asbytes()),
            max_file_bytes=1024,
        )
        with ParamikoSFTPTransport(cfg) as tr:
            with pytest.raises(SFTPInvalidFileError) as exc_big:
                tr.read_bytes("/outbound/honest_big.pdf", max_bytes=1024)
            assert exc_big.value.error_code == "SFTP_FILE_TOO_LARGE"
            assert "/outbound/honest_big.pdf" not in state.open_paths

            with pytest.raises(SFTPInvalidFileError) as exc_stream:
                tr.read_bytes("/outbound/deceptive.pdf", max_bytes=1024)
            assert exc_stream.value.error_code == "SFTP_FILE_TOO_LARGE"

        assert server.wait_all_closed()
        server.assert_strictly_read_only()


# ---------------------------------------------------------------------------
# 11. Timeouts & Interrupted Mid-Stream Transfer
# ---------------------------------------------------------------------------


def test_live_paramiko_timeouts_and_interrupted_mid_stream_transfer(tmp_path: Path) -> None:
    sftp_root = tmp_path / "sftp_root"
    outbound = sftp_root / "outbound"
    host_key = _generate_ed25519_keypair(tmp_path / "host")

    poll_now = datetime(2026, 12, 19, 14, 0, 0, tzinfo=timezone.utc)
    old_mtime = float(int((poll_now - timedelta(seconds=60)).timestamp()))
    payload = _make_synthetic_pdf(page_count=1, seed=b"M" * 4000)
    _write_remote_file(outbound / "stream.pdf", payload, mtime=old_mtime)

    # 11a. Slow SSH banner exceeds connect_timeout_seconds
    state_slow_banner = LoopbackSFTPState(root_dir=sftp_root, host_key=host_key, slow_banner_seconds=2.5)
    with LoopbackSFTPServer(state_slow_banner) as server:
        cfg_banner = _make_live_config(
            server,
            host_key_fingerprint=compute_host_key_sha256_fingerprint(host_key.asbytes()),
            connect_timeout_seconds=0.4,
        )
        t0 = time.monotonic()
        with pytest.raises(SFTPConnectionError) as exc_banner:
            ParamikoSFTPTransport(cfg_banner).connect()
        elapsed = time.monotonic() - t0
        assert elapsed < 2.2, f"Banner timeout did not bound connect duration: {elapsed:.2f}s"
        assert exc_banner.value.error_code == "SFTP_TIMEOUT", f"Got {exc_banner.value.error_code}: {exc_banner.value}"

    # 11b. Slow read exceeds operation_timeout_seconds (channel timeout)
    state_slow_read = LoopbackSFTPState(root_dir=sftp_root, host_key=host_key, slow_read_seconds=2.5)
    with LoopbackSFTPServer(state_slow_read) as server:
        cfg_read_to = _make_live_config(
            server,
            host_key_fingerprint=compute_host_key_sha256_fingerprint(host_key.asbytes()),
            connect_timeout_seconds=5.0,
            operation_timeout_seconds=0.4,
        )
        tr = ParamikoSFTPTransport(cfg_read_to)
        tr.connect()
        try:
            t0 = time.monotonic()
            with pytest.raises(SFTPConnectionError) as exc_read_to:
                tr.read_bytes("/outbound/stream.pdf", max_bytes=1024 * 1024)
            elapsed = time.monotonic() - t0
            assert elapsed < 2.2, f"Channel timeout did not bound read duration: {elapsed:.2f}s"
            assert exc_read_to.value.error_code == "SFTP_TIMEOUT"
        finally:
            tr.close()
        assert tr.is_connected is False

    # 11c. Interrupted mid-stream transfer (server drops SSH transport mid-read)
    state_drop = LoopbackSFTPState(
        root_dir=sftp_root,
        host_key=host_key,
        drop_socket_during_read_paths={"/outbound/stream.pdf"},
    )
    with LoopbackSFTPServer(state_drop) as server:
        cfg_drop = _make_live_config(
            server,
            host_key_fingerprint=compute_host_key_sha256_fingerprint(host_key.asbytes()),
        )
        with ParamikoSFTPTransport(cfg_drop) as tr:
            with pytest.raises((SFTPIncompleteUploadError, SFTPConnectionError)) as exc_drop:
                tr.read_bytes("/outbound/stream.pdf", max_bytes=1024 * 1024)
            assert exc_drop.value.error_code in {
                "SFTP_SIZE_CHANGED_DURING_READ",
                "SFTP_CONNECTION_FAILED",
                "SFTP_TIMEOUT",
            }
        assert server.wait_all_closed()

    # 11d. Closed loopback port fails cleanly without hanging
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    probe.bind(("127.0.0.1", 0))
    closed_port = probe.getsockname()[1]
    probe.close()
    cfg_closed = SFTPConnectionConfig(
        host="127.0.0.1",
        port=closed_port,
        username="eureka_pull",
        password="pw",
        host_key_fingerprint=compute_host_key_sha256_fingerprint(host_key.asbytes()),
        connect_timeout_seconds=1.0,
    )
    with pytest.raises(SFTPConnectionError) as exc_closed:
        ParamikoSFTPTransport(cfg_closed).connect()
    assert exc_closed.value.error_code in {"SFTP_CONNECTION_FAILED", "SFTP_TIMEOUT"}


# ---------------------------------------------------------------------------
# 12. Resource Cleanup (Zero Leaked Sockets or Paramiko Transport Threads)
# ---------------------------------------------------------------------------


def test_live_paramiko_resource_cleanup_no_leaked_threads_or_sockets(tmp_path: Path) -> None:
    sftp_root = tmp_path / "sftp_root"
    outbound = sftp_root / "outbound"
    host_key = _generate_ed25519_keypair(tmp_path / "host")
    rogue_key = _generate_ed25519_keypair(tmp_path / "rogue")
    _write_remote_file(
        outbound / "loksatta__cleanup__2026-12-19.pdf",
        _make_synthetic_pdf(page_count=1),
        mtime=1700000000.0,
    )

    baseline_threads = set(t.ident for t in _active_paramiko_transport_threads())
    state = LoopbackSFTPState(root_dir=sftp_root, host_key=host_key, expected_password="right-password")
    with LoopbackSFTPServer(state) as server:
        good_fp = compute_host_key_sha256_fingerprint(host_key.asbytes())
        bad_fp = compute_host_key_sha256_fingerprint(rogue_key.asbytes())

        # Successful cycle
        cfg_ok = _make_live_config(server, password="right-password", host_key_fingerprint=good_fp)
        tr_ok = ParamikoSFTPTransport(cfg_ok)
        tr_ok.connect()
        assert tr_ok.is_connected is True
        _ = tr_ok.list_entries("/outbound")
        _ = tr_ok.read_bytes("/outbound/loksatta__cleanup__2026-12-19.pdf", max_bytes=1024 * 1024)
        tr_ok.close()
        assert tr_ok.is_connected is False
        assert tr_ok.host_key_verified is False

        # Host-key failure cycle
        cfg_hk = _make_live_config(server, password="right-password", host_key_fingerprint=bad_fp)
        tr_hk = ParamikoSFTPTransport(cfg_hk)
        with pytest.raises(SFTPHostKeyMismatchError):
            tr_hk.connect()
        assert tr_hk.is_connected is False

        # Auth failure cycle
        cfg_auth = _make_live_config(server, password="wrong-password", host_key_fingerprint=good_fp)
        tr_auth = ParamikoSFTPTransport(cfg_auth)
        with pytest.raises(SFTPConnectionError):
            tr_auth.connect()
        assert tr_auth.is_connected is False

        assert server.wait_all_closed(timeout=3.0)
        assert state.connections_accepted == state.connections_closed == 3

    # Give Paramiko daemon Transport threads a brief bounded window to exit after socket close
    deadline = time.monotonic() + 2.0
    leaked: List[threading.Thread] = []
    while time.monotonic() < deadline:
        leaked = [t for t in _active_paramiko_transport_threads() if t.ident not in baseline_threads]
        if not leaked:
            break
        time.sleep(0.05)
    assert leaked == [], f"Leaked Paramiko Transport threads: {leaked}"


# ---------------------------------------------------------------------------
# 13. PG16-Capable End-to-End Test (Gated on EUREKA_TEST_DB_URL — Port 5433)
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def pg16_engine():
    if not RAW_TEST_URL:
        pytest.skip("EUREKA_TEST_DB_URL not set; skipping live SSH2/SFTP -> PG16 integration test.")
    valid_url = validate_strict_migration_target(RAW_TEST_URL)
    engine = create_engine(valid_url)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:
        engine.dispose()
        pytest.skip(f"PostgreSQL 16 disposable DB unreachable at {get_sanitized_url(valid_url)}: {type(exc).__name__}")

    backend_dir = Path(__file__).resolve().parent.parent
    cfg = Config(str(backend_dir / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend_dir / "alembic"))
    cfg.set_main_option("sqlalchemy.url", valid_url)
    command.upgrade(cfg, "head")
    try:
        yield engine
    finally:
        engine.dispose()


def test_live_paramiko_sftp_to_pg16_acquisition_and_dedup(pg16_engine, tmp_path: Path) -> None:
    """Live Paramiko SSH2/SFTP -> SFTPPullAdapter -> EditionBundle -> NewspaperAcquisitionService
    -> LocalNewspaperStorage -> PostgreSQL 16 -> newspaper_job_outbox + repeat-poll deduplication."""
    sftp_root = tmp_path / "pg_live_sftp"
    outbound = sftp_root / "outbound"
    storage = LocalNewspaperStorage(tmp_path / "pg_live_storage")
    host_key = _generate_ed25519_keypair(tmp_path / "pg_server_ed25519")
    client_key_path = tmp_path / "pg_client_ed25519"
    client_key = _generate_ed25519_keypair(client_key_path)

    pub_code = f"loksatta_p4d1_{uuid.uuid4().hex[:8]}"
    poll_now = datetime(2026, 12, 19, 15, 0, 0, tzinfo=timezone.utc)
    stable_mtime = float(int((poll_now - timedelta(seconds=60)).timestamp()))

    pdf_bytes = _make_synthetic_pdf(page_count=2, seed=pub_code.encode("ascii"))
    pdf_sha = compute_sha256_bytes(pdf_bytes)
    remote_name = f"{pub_code}__mumbai-live__2026-12-19.pdf"
    _write_remote_file(outbound / remote_name, pdf_bytes, mtime=stable_mtime)
    _write_remote_file(
        outbound / f"{remote_name}.manifest.json",
        json.dumps(
            {
                "publication_code": pub_code,
                "publication_name": f"Loksatta Live {pub_code}",
                "edition_code": "mumbai-live",
                "publish_date": "2026-12-19",
                "sha256": pdf_sha,
                "source_reference": f"live-pg16-{pub_code}",
            }
        ).encode("utf-8"),
        mtime=stable_mtime,
    )

    state = LoopbackSFTPState(
        root_dir=sftp_root,
        host_key=host_key,
        expected_password=None,
        expected_client_key_bytes=client_key.asbytes(),
        allowed_auth_methods="publickey",
    )
    with LoopbackSFTPServer(state) as server:
        kh_path = _write_known_hosts(tmp_path / "pg_known_hosts", server.host, server.port, [host_key])
        settings = _make_enabled_settings(
            storage.root_dir,
            NEWSPAPER_SFTP_HOST=server.host,
            NEWSPAPER_SFTP_PORT=server.port,
            NEWSPAPER_SFTP_KNOWN_HOSTS_PATH=str(kh_path),
            NEWSPAPER_SFTP_HOST_KEY_FINGERPRINT=compute_host_key_sha256_fingerprint(host_key.asbytes()),
            NEWSPAPER_SFTP_PRIVATE_KEY_PATH=str(client_key_path),
        )
        cfg = SFTPConnectionConfig.from_settings(settings, stability_recheck_delay_seconds=0.05)
        service = NewspaperAcquisitionService(settings=settings)

        # First live poll: registers 1 edition + 2 outbox jobs
        with Session(pg16_engine) as session:
            summary_1 = poll_sftp_feed(
                session,
                storage,
                config=cfg,
                acquisition_service=service,
                transport=ParamikoSFTPTransport(cfg),
                settings=settings,
                now=poll_now,
            )
            session.commit()

            assert summary_1.status == "ok"
            assert summary_1.acquired_count == 1
            assert summary_1.deduplicated_count == 0
            assert summary_1.failed_count == 0
            assert summary_1.outcomes[0].acquisition_outcome is not None
            edition_id = summary_1.outcomes[0].acquisition_outcome.edition_id
            assert summary_1.outcomes[0].acquisition_outcome.outbox_jobs_created == 2

            edition = session.get(NewspaperEdition, edition_id)
            assert edition is not None
            assert edition.source_type == "sftp_pull"
            assert edition.source_reference == f"sftp://{server.host}:{server.port}/outbound/{remote_name}"
            assert edition.status == NewspaperEditionStatus.QUEUED.value
            assert edition.metadata_json["host_key_verified"] is True
            assert storage.read_bytes(edition.original_asset_key, expected_sha256=pdf_sha) == pdf_bytes
            outbox_count_1 = session.execute(
                select(func.count(NewspaperJobOutbox.id)).where(NewspaperJobOutbox.edition_id == edition_id)
            ).scalar_one()
            assert outbox_count_1 == 2

        # Second live poll: idempotent deduplication (0 extra editions, 0 extra outbox jobs)
        with Session(pg16_engine) as session:
            summary_2 = poll_sftp_feed(
                session,
                storage,
                config=cfg,
                acquisition_service=service,
                transport=ParamikoSFTPTransport(cfg),
                settings=settings,
                now=poll_now,
            )
            session.commit()

            assert summary_2.status == "ok"
            assert summary_2.acquired_count == 0
            assert summary_2.deduplicated_count == 1
            assert summary_2.failed_count == 0
            assert summary_2.outcomes[0].acquisition_outcome is not None
            assert summary_2.outcomes[0].acquisition_outcome.edition_id == edition_id
            assert summary_2.outcomes[0].acquisition_outcome.outbox_jobs_created == 0

            ed_count = session.execute(
                select(func.count(NewspaperEdition.id)).where(NewspaperEdition.original_sha256 == pdf_sha)
            ).scalar_one()
            outbox_count_2 = session.execute(
                select(func.count(NewspaperJobOutbox.id)).where(NewspaperJobOutbox.edition_id == edition_id)
            ).scalar_one()
            assert ed_count == 1
            assert outbox_count_2 == 2

        assert server.wait_all_closed()
        server.assert_strictly_read_only()
