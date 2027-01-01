"""Source-neutral outbound pull-only SFTP acquisition adapter (Phase 4D).

Security & Isolation Guarantees:
- Strictly outbound and pull-only: never starts an inbound SFTP server and never issues write,
  rename, delete, chmod, or mkdir operations against the remote SFTP host.
- Strict host-key verification: requires `known_hosts_path` and/or pinned SHA-256
  `host_key_fingerprint`; uses `RejectPolicy` (never `AutoAddPolicy` or `WarningPolicy`).
- Lazy `paramiko` import inside `ParamikoSFTPTransport.connect()` so core API and non-SFTP
  workers run with zero runtime dependency on `paramiko`.
- Bounded operations: enforced connect/operation timeouts, `max_files_per_poll`, `max_file_bytes`,
  streaming byte cap during read, and two-probe + post-read upload stability checks.
- No guessed publisher feed parsing: only accepts explicit `<filename>.manifest.json` sidecars or
  deterministic simulator filenames `<publication_code>__<edition_code>__<YYYY-MM-DD>.(pdf|zip)`.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import math
import os
import posixpath
import stat as stat_module
import time
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Protocol, Sequence, Set, Tuple

from sqlalchemy.orm import Session

from eureka.core.config import Settings, get_settings
from eureka.newspaper.adapters import BaseNewspaperAdapter, DirectUploadAdapter
from eureka.newspaper.contracts import CODE_SLUG_RE, SHA256_RE, EditionBundle
from eureka.newspaper.repositories import require_newspaper_pipeline_enabled
from eureka.newspaper.services import (
    AcquisitionOutcome,
    DuplicateEditionConflictError,
    NewspaperAcquisitionService,
)
from eureka.newspaper.storage import LocalNewspaperStorage
from eureka.newspaper.validators import (
    DEFAULT_MAX_UPLOAD_BYTES,
    PDFPageCounter,
    PackageValidationError,
    sanitize_upload_filename,
)

logger = logging.getLogger("eureka.newspaper.sftp")

DEFAULT_ALLOWED_SFTP_EXTENSIONS: Tuple[str, ...] = (".pdf", ".zip")
DEFAULT_IGNORE_INCOMPLETE_SUFFIXES: Tuple[str, ...] = (".part", ".tmp", ".uploading", ".crdownload")
MANIFEST_SIDECAR_SUFFIX = ".manifest.json"
SHA256_SIDECAR_SUFFIX = ".sha256"
MAX_SIDECAR_BYTES = 64 * 1024  # 64 KiB cap for JSON/checksum sidecars
ISO_DATE_RE_STR = r"^\d{4}-\d{2}-\d{2}$"


# ---------------------------------------------------------------------------
# Classified SFTP Acquisition Error Hierarchy
# ---------------------------------------------------------------------------


class SFTPAcquisitionError(RuntimeError):
    """Base error raised by pull-only SFTP acquisition with stable machine-readable code."""

    def __init__(self, message: str, *, error_code: str = "SFTP_ACQUISITION_ERROR") -> None:
        super().__init__(message)
        self.error_code = error_code


class SFTPConnectionError(SFTPAcquisitionError):
    """Raised on connection, DNS/socket, authentication, timeout, or missing client failures."""

    def __init__(self, message: str, *, error_code: str = "SFTP_CONNECTION_ERROR") -> None:
        super().__init__(message, error_code=error_code)


class SFTPHostKeyMismatchError(SFTPAcquisitionError):
    """Raised when SSH host-key verification fails or strict verification config is missing."""

    def __init__(self, message: str, *, error_code: str = "SFTP_HOST_KEY_MISMATCH") -> None:
        super().__init__(message, error_code=error_code)


class SFTPIncompleteUploadError(SFTPAcquisitionError):
    """Raised when a remote file appears still uploading, unstable, empty, or marked incomplete."""

    def __init__(self, message: str, *, error_code: str = "SFTP_INCOMPLETE_UPLOAD") -> None:
        super().__init__(message, error_code=error_code)


class SFTPInvalidFileError(SFTPAcquisitionError):
    """Raised on symlinks, non-regular files, invalid extensions/sizes, bad metadata, or bad packages."""

    def __init__(self, message: str, *, error_code: str = "SFTP_INVALID_FILE") -> None:
        super().__init__(message, error_code=error_code)


# ---------------------------------------------------------------------------
# Host-Key Fingerprint & Path Helpers
# ---------------------------------------------------------------------------


def compute_host_key_sha256_fingerprint(raw_key_bytes: bytes) -> str:
    """Compute OpenSSH-style SHA-256 host-key fingerprint (`SHA256:<base64_nopad>`)."""
    if not isinstance(raw_key_bytes, (bytes, bytearray)) or len(raw_key_bytes) == 0:
        raise SFTPHostKeyMismatchError(
            "Remote server host key bytes cannot be empty.",
            error_code="SFTP_HOST_KEY_INVALID",
        )
    digest = hashlib.sha256(bytes(raw_key_bytes)).digest()
    encoded = base64.b64encode(digest).decode("ascii").rstrip("=")
    return f"SHA256:{encoded}"


def _normalize_fingerprint_value(fingerprint: str) -> Tuple[str, str]:
    """Normalize a SHA-256 fingerprint into ('hex' | 'b64', normalized_value)."""
    raw = (fingerprint or "").strip()
    if not raw:
        raise SFTPHostKeyMismatchError(
            "Host-key SHA-256 fingerprint cannot be empty.",
            error_code="SFTP_HOST_KEY_NOT_CONFIGURED",
        )
    if raw.lower().startswith("sha256:"):
        raw = raw.split(":", 1)[1].strip()

    hex_candidate = raw.replace(":", "").lower()
    if len(hex_candidate) == 64 and all(ch in "0123456789abcdef" for ch in hex_candidate):
        return "hex", hex_candidate

    return "b64", raw.rstrip("=")


def verify_host_key_fingerprint(expected_fingerprint: str, actual_key_bytes: bytes) -> bool:
    """Verify raw SSH server host-key bytes against an expected SHA-256 fingerprint."""
    kind, normalized_expected = _normalize_fingerprint_value(expected_fingerprint)
    digest = hashlib.sha256(bytes(actual_key_bytes)).digest()
    if kind == "hex":
        actual_hex = digest.hex()
        return hmac.compare_digest(actual_hex, normalized_expected)
    actual_b64 = base64.b64encode(digest).decode("ascii").rstrip("=")
    return hmac.compare_digest(actual_b64, normalized_expected)


def _validate_remote_posix_path(remote_path: str, *, allow_root: bool = True) -> str:
    """Validate and normalize a remote POSIX SFTP path without traversal or unsafe characters."""
    if not isinstance(remote_path, str) or not remote_path.strip():
        raise SFTPInvalidFileError("Remote SFTP path cannot be empty.", error_code="SFTP_UNSAFE_PATH")
    raw = remote_path.strip()
    if "\x00" in raw or "\\" in raw or ":" in raw:
        raise SFTPInvalidFileError(
            f"Unsafe characters in remote SFTP path: {remote_path!r}",
            error_code="SFTP_UNSAFE_PATH",
        )
    raw_parts = [part for part in raw.split("/") if part != ""]
    if any(part in (".", "..") for part in raw_parts):
        raise SFTPInvalidFileError(
            f"Path traversal sequence rejected in remote SFTP path: {remote_path!r}",
            error_code="SFTP_UNSAFE_PATH",
        )
    normalized = "/" + "/".join(raw_parts) if raw_parts else "/"
    if not allow_root and normalized == "/":
        raise SFTPInvalidFileError("Remote SFTP file path cannot be '/'.", error_code="SFTP_UNSAFE_PATH")
    return normalized


def _join_remote_posix_path(remote_dir: str, filename: str) -> str:
    base_dir = _validate_remote_posix_path(remote_dir, allow_root=True)
    if not filename or "/" in filename or "\\" in filename or "\x00" in filename or filename in (".", ".."):
        raise SFTPInvalidFileError(
            f"Unsafe remote filename: {filename!r}",
            error_code="SFTP_UNSAFE_FILENAME",
        )
    return f"/{filename}" if base_dir == "/" else posixpath.join(base_dir, filename)


# ---------------------------------------------------------------------------
# Configuration & Remote Entry Data Structures
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SFTPConnectionConfig:
    """Bounded configuration for authorized pull-only outbound SFTP acquisition."""

    host: str
    port: int = 22
    username: str = ""
    known_hosts_path: Optional[str] = None
    host_key_fingerprint: Optional[str] = None
    private_key_path: Optional[str] = None
    private_key_passphrase: Optional[str] = field(default=None, repr=False)
    password: Optional[str] = field(default=None, repr=False)
    remote_dir: str = "/outbound"
    connect_timeout_seconds: float = 10.0
    operation_timeout_seconds: float = 30.0
    min_file_stability_seconds: float = 5.0
    stability_recheck_delay_seconds: float = 0.5
    max_files_per_poll: int = 10
    max_file_bytes: int = DEFAULT_MAX_UPLOAD_BYTES
    allowed_extensions: Tuple[str, ...] = DEFAULT_ALLOWED_SFTP_EXTENSIONS
    ignore_suffixes: Tuple[str, ...] = DEFAULT_IGNORE_INCOMPLETE_SUFFIXES
    custom_pdf_page_counter: Optional[PDFPageCounter] = None

    def __post_init__(self) -> None:
        norm_host = (self.host or "").strip()
        if not norm_host or any(ch.isspace() for ch in norm_host) or "\x00" in norm_host:
            raise SFTPConnectionError(
                "SFTP host must be a non-empty hostname without whitespace.",
                error_code="SFTP_CONFIG_INVALID",
            )
        object.__setattr__(self, "host", norm_host)

        port_val = int(self.port)
        if not (1 <= port_val <= 65535):
            raise SFTPConnectionError(
                f"SFTP port must be between 1 and 65535, got {self.port!r}.",
                error_code="SFTP_CONFIG_INVALID",
            )
        object.__setattr__(self, "port", port_val)

        norm_user = (self.username or "").strip()
        if not norm_user or "\x00" in norm_user:
            raise SFTPConnectionError(
                "SFTP username cannot be empty.",
                error_code="SFTP_CONFIG_INVALID",
            )
        object.__setattr__(self, "username", norm_user)

        kh = (self.known_hosts_path or "").strip() or None
        fp = (self.host_key_fingerprint or "").strip() or None
        pk = (self.private_key_path or "").strip() or None
        object.__setattr__(self, "known_hosts_path", kh)
        object.__setattr__(self, "host_key_fingerprint", fp)
        object.__setattr__(self, "private_key_path", pk)

        if self.password == "":
            object.__setattr__(self, "password", None)
        if self.private_key_passphrase == "":
            object.__setattr__(self, "private_key_passphrase", None)

        norm_dir = _validate_remote_posix_path(self.remote_dir, allow_root=True)
        object.__setattr__(self, "remote_dir", norm_dir)

        conn_t = float(self.connect_timeout_seconds)
        if not math.isfinite(conn_t) or conn_t <= 0.0 or conn_t > 300.0:
            raise SFTPConnectionError(
                f"connect_timeout_seconds must be > 0 and <= 300, got {self.connect_timeout_seconds!r}.",
                error_code="SFTP_CONFIG_INVALID",
            )
        object.__setattr__(self, "connect_timeout_seconds", conn_t)

        op_t = float(self.operation_timeout_seconds)
        if not math.isfinite(op_t) or op_t <= 0.0 or op_t > 600.0:
            raise SFTPConnectionError(
                f"operation_timeout_seconds must be > 0 and <= 600, got {self.operation_timeout_seconds!r}.",
                error_code="SFTP_CONFIG_INVALID",
            )
        object.__setattr__(self, "operation_timeout_seconds", op_t)

        stab_s = float(self.min_file_stability_seconds)
        if not math.isfinite(stab_s) or stab_s < 0.0 or stab_s > 86400.0:
            raise SFTPConnectionError(
                f"min_file_stability_seconds must be >= 0 and <= 86400, got {self.min_file_stability_seconds!r}.",
                error_code="SFTP_CONFIG_INVALID",
            )
        object.__setattr__(self, "min_file_stability_seconds", stab_s)

        recheck_s = float(self.stability_recheck_delay_seconds)
        if not math.isfinite(recheck_s) or recheck_s < 0.0 or recheck_s > 60.0:
            raise SFTPConnectionError(
                "stability_recheck_delay_seconds must be >= 0 and <= 60, "
                f"got {self.stability_recheck_delay_seconds!r}.",
                error_code="SFTP_CONFIG_INVALID",
            )
        object.__setattr__(self, "stability_recheck_delay_seconds", recheck_s)

        max_files = int(self.max_files_per_poll)
        if max_files < 1 or max_files > 1000:
            raise SFTPConnectionError(
                f"max_files_per_poll must be between 1 and 1000, got {self.max_files_per_poll!r}.",
                error_code="SFTP_CONFIG_INVALID",
            )
        object.__setattr__(self, "max_files_per_poll", max_files)

        max_bytes = int(self.max_file_bytes)
        if max_bytes < 1:
            raise SFTPConnectionError(
                f"max_file_bytes must be >= 1, got {self.max_file_bytes!r}.",
                error_code="SFTP_CONFIG_INVALID",
            )
        object.__setattr__(self, "max_file_bytes", max_bytes)

        norm_exts = tuple(
            ext.strip().lower() if ext.strip().startswith(".") else f".{ext.strip().lower()}"
            for ext in self.allowed_extensions
            if ext and ext.strip()
        )
        if not norm_exts:
            raise SFTPConnectionError("allowed_extensions cannot be empty.", error_code="SFTP_CONFIG_INVALID")
        object.__setattr__(self, "allowed_extensions", norm_exts)

        norm_ignores = tuple(
            suf.strip().lower() if suf.strip().startswith(".") else f".{suf.strip().lower()}"
            for suf in self.ignore_suffixes
            if suf and suf.strip()
        )
        object.__setattr__(self, "ignore_suffixes", norm_ignores)

    @classmethod
    def from_settings(
        cls,
        settings: Optional[Settings] = None,
        *,
        password: Optional[str] = None,
        private_key_passphrase: Optional[str] = None,
        stability_recheck_delay_seconds: float = 0.5,
        max_file_bytes: int = DEFAULT_MAX_UPLOAD_BYTES,
        allowed_extensions: Tuple[str, ...] = DEFAULT_ALLOWED_SFTP_EXTENSIONS,
        ignore_suffixes: Tuple[str, ...] = DEFAULT_IGNORE_INCOMPLETE_SUFFIXES,
        custom_pdf_page_counter: Optional[PDFPageCounter] = None,
    ) -> "SFTPConnectionConfig":
        """Build a validated SFTPConnectionConfig from application Settings."""
        cfg = settings or get_settings()
        host = (cfg.NEWSPAPER_SFTP_HOST or "").strip()
        username = (cfg.NEWSPAPER_SFTP_USERNAME or "").strip()
        if not host or not username:
            raise SFTPConnectionError(
                "SFTP acquisition requires NEWSPAPER_SFTP_HOST and NEWSPAPER_SFTP_USERNAME.",
                error_code="SFTP_CONFIG_INCOMPLETE",
            )

        resolved_password = password if password is not None else os.getenv("NEWSPAPER_SFTP_PASSWORD")
        resolved_passphrase = (
            private_key_passphrase
            if private_key_passphrase is not None
            else os.getenv("NEWSPAPER_SFTP_PRIVATE_KEY_PASSPHRASE")
        )

        return cls(
            host=host,
            port=int(cfg.NEWSPAPER_SFTP_PORT),
            username=username,
            known_hosts_path=cfg.NEWSPAPER_SFTP_KNOWN_HOSTS_PATH,
            host_key_fingerprint=cfg.NEWSPAPER_SFTP_HOST_KEY_FINGERPRINT,
            private_key_path=cfg.NEWSPAPER_SFTP_PRIVATE_KEY_PATH,
            private_key_passphrase=resolved_passphrase,
            password=resolved_password,
            remote_dir=cfg.NEWSPAPER_SFTP_REMOTE_DIR,
            connect_timeout_seconds=float(cfg.NEWSPAPER_SFTP_CONNECT_TIMEOUT_SECONDS),
            operation_timeout_seconds=float(cfg.NEWSPAPER_SFTP_OPERATION_TIMEOUT_SECONDS),
            min_file_stability_seconds=float(cfg.NEWSPAPER_SFTP_MIN_FILE_STABILITY_SECONDS),
            stability_recheck_delay_seconds=stability_recheck_delay_seconds,
            max_files_per_poll=int(cfg.NEWSPAPER_SFTP_MAX_FILES_PER_POLL),
            max_file_bytes=max_file_bytes,
            allowed_extensions=allowed_extensions,
            ignore_suffixes=ignore_suffixes,
            custom_pdf_page_counter=custom_pdf_page_counter,
        )


@dataclass(frozen=True)
class SFTPRemoteEntry:
    """Immutable metadata snapshot for one remote SFTP entry."""

    filename: str
    remote_path: str
    size_bytes: int
    mtime: float
    is_regular_file: bool = True
    is_symlink: bool = False
    permissions: Optional[int] = None


# ---------------------------------------------------------------------------
# Read-Only Transport Protocol, Lazy Paramiko Client & Isolated Simulator
# ---------------------------------------------------------------------------


class SFTPTransportProtocol(Protocol):
    """Strictly read-only SFTP transport contract for pull-only acquisition."""

    host_key_verified: bool

    def connect(self) -> None:
        ...

    def list_entries(self, remote_dir: str) -> Sequence[SFTPRemoteEntry]:
        ...

    def stat(self, remote_path: str) -> SFTPRemoteEntry:
        ...

    def read_bytes(self, remote_path: str, *, max_bytes: int) -> bytes:
        ...

    def close(self) -> None:
        ...


def _classify_paramiko_error(exc: Exception, *, host: str, port: int) -> SFTPAcquisitionError:
    """Map Paramiko / socket exceptions into classified SFTPAcquisitionError subclasses."""
    if isinstance(exc, SFTPAcquisitionError):
        return exc

    cls_name = type(exc).__name__
    msg = str(exc)
    lower_msg = msg.lower()

    if cls_name in ("BadHostKeyException", "InvalidHostKey"):
        return SFTPHostKeyMismatchError(
            f"SSH host key mismatch for {host}:{port}: {msg}",
            error_code="SFTP_HOST_KEY_MISMATCH",
        )
    if cls_name == "SSHException" and (
        "not found in known_hosts" in lower_msg
        or "unknown host" in lower_msg
        or "host key" in lower_msg
        or "reject" in lower_msg
    ):
        return SFTPHostKeyMismatchError(
            f"SSH host key rejected for {host}:{port}: {msg}",
            error_code="SFTP_HOST_KEY_UNKNOWN",
        )
    if cls_name in ("AuthenticationException", "BadAuthenticationType", "PasswordRequiredException"):
        return SFTPConnectionError(
            f"SFTP authentication failed for {host}:{port} ({cls_name}).",
            error_code="SFTP_AUTH_FAILED",
        )
    cause = getattr(exc, "__cause__", None)
    context = getattr(exc, "__context__", None)
    if (
        isinstance(exc, TimeoutError)
        or isinstance(cause, TimeoutError)
        or isinstance(context, TimeoutError)
        or cls_name in ("timeout", "TimeoutError")
        or "timed out" in lower_msg
    ):
        return SFTPConnectionError(
            f"SFTP operation timed out connecting to {host}:{port}: {msg}",
            error_code="SFTP_TIMEOUT",
        )
    if isinstance(exc, OSError) or cls_name in ("NoValidConnectionsError", "SSHException", "gaierror"):
        return SFTPConnectionError(
            f"SFTP connection failed for {host}:{port} ({cls_name}): {msg}",
            error_code="SFTP_CONNECTION_FAILED",
        )
    return SFTPConnectionError(
        f"SFTP transport error for {host}:{port} ({cls_name}): {msg}",
        error_code="SFTP_CONNECTION_FAILED",
    )


def _entry_from_sftp_attrs(filename: str, remote_path: str, attr: Any) -> SFTPRemoteEntry:
    mode = getattr(attr, "st_mode", None)
    longname = str(getattr(attr, "longname", "") or "")
    if mode is not None:
        is_symlink = bool(stat_module.S_ISLNK(mode))
        is_regular = bool(stat_module.S_ISREG(mode) and not is_symlink)
        perms = stat_module.S_IMODE(mode)
    elif longname:
        is_symlink = longname.startswith("l")
        is_regular = longname.startswith("-") and not is_symlink
        perms = None
    else:
        is_symlink = False
        is_regular = False
        perms = None

    size_val = int(getattr(attr, "st_size", 0) or 0)
    mtime_val = float(getattr(attr, "st_mtime", 0.0) or 0.0)
    return SFTPRemoteEntry(
        filename=filename,
        remote_path=remote_path,
        size_bytes=size_val,
        mtime=mtime_val,
        is_regular_file=is_regular,
        is_symlink=is_symlink,
        permissions=perms,
    )


def _extract_revoked_known_hosts_fingerprints(known_hosts_path: Path, host: str, port: int) -> Set[str]:
    """Return normalized SHA-256 fingerprints for any `@revoked` entries targeting `(host, port)`."""
    target_tokens = {f"[{host}]:{port}"}
    if port == 22:
        target_tokens.add(host)

    try:
        lines = known_hosts_path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise SFTPHostKeyMismatchError(
            f"Unable to read known_hosts file {known_hosts_path}: {exc}",
            error_code="SFTP_KNOWN_HOSTS_MISSING",
        ) from exc

    revoked: Set[str] = set()
    for raw_line in lines:
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        if len(parts) >= 4 and parts[0].lower() == "@revoked":
            host_field, _algo, key_b64 = parts[1], parts[2], parts[3]
            entry_hosts = {h.strip() for h in host_field.split(",") if h.strip()}
            if not (entry_hosts & target_tokens):
                continue
            try:
                key_bytes = base64.b64decode(key_b64.encode("ascii"), validate=True)
            except Exception as exc:
                raise SFTPHostKeyMismatchError(
                    f"Malformed @revoked host-key entry for {host}:{port} in known_hosts.",
                    error_code="SFTP_HOST_KEY_REVOKED",
                ) from exc
            revoked.add(compute_host_key_sha256_fingerprint(key_bytes))
    return revoked


def _load_paramiko_host_keys_skipping_markers(paramiko: Any, known_hosts_path: Path) -> Any:
    """Load `known_hosts_path` into Paramiko HostKeys, skipping `@`-prefixed OpenSSH marker lines.

    Paramiko's `HostKeyEntry.from_line()` attempts to base64-decode the key algorithm token on
    `@revoked` lines and raises `InvalidHostKey`. Marker lines are handled separately (with
    `@revoked` enforced strictly by `_extract_revoked_known_hosts_fingerprints`).
    """
    raw_lines = known_hosts_path.read_text(encoding="utf-8").splitlines()
    has_markers = any(line.lstrip().startswith("@") for line in raw_lines)
    if not has_markers:
        return paramiko.HostKeys(str(known_hosts_path))

    import tempfile

    filtered_lines = [line for line in raw_lines if not line.lstrip().startswith("@")]
    tmp_path: Optional[Path] = None
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", delete=False, suffix=".known_hosts") as fh:
            fh.write("\n".join(filtered_lines) + ("\n" if filtered_lines else ""))
            tmp_path = Path(fh.name)
        return paramiko.HostKeys(str(tmp_path))
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink()
            except OSError:
                pass


def _load_verified_paramiko_host_keys(
    client: Any,
    paramiko: Any,
    *,
    known_hosts_path: Path,
    host: str,
    port: int,
    expected_fingerprint: Optional[str],
) -> None:
    """Populate `client`'s in-memory HostKeys with only non-revoked, pin-matching keys BEFORE connect/auth."""
    revoked_fps = _extract_revoked_known_hosts_fingerprints(known_hosts_path, host, port)
    loaded_keys = _load_paramiko_host_keys_skipping_markers(paramiko, known_hosts_path)
    target_keys = client.get_host_keys()
    server_hostkey_name = host if port == 22 else f"[{host}]:{port}"

    entry_keys = loaded_keys.lookup(server_hostkey_name)
    if entry_keys is None:
        # Unknown host: leave target_keys empty so RejectPolicy fails closed before sending credentials.
        return

    kept_count = 0
    saw_revoked = False
    for key_type, pkey in entry_keys.items():
        if pkey is None or not hasattr(pkey, "asbytes"):
            continue
        key_bytes = pkey.asbytes()
        key_fp = compute_host_key_sha256_fingerprint(key_bytes)
        if key_fp in revoked_fps:
            saw_revoked = True
            continue
        if expected_fingerprint and not verify_host_key_fingerprint(expected_fingerprint, key_bytes):
            continue
        target_keys.add(server_hostkey_name, key_type, pkey)
        kept_count += 1

    if kept_count == 0:
        if saw_revoked:
            raise SFTPHostKeyMismatchError(
                f"Host key for {host}:{port} is marked @revoked in known_hosts.",
                error_code="SFTP_HOST_KEY_REVOKED",
            )
        raise SFTPHostKeyMismatchError(
            f"known_hosts entry for {host}:{port} does not match pinned SHA-256 host-key fingerprint.",
            error_code="SFTP_HOST_KEY_MISMATCH",
        )


class ParamikoSFTPTransport:
    """Read-only outbound SFTP transport backed by lazy-imported `paramiko`.

    Never imports `paramiko` at module load time, never enables `AutoAddPolicy`, and always
    enforces `known_hosts` (`RejectPolicy`) and/or a pinned SHA-256 host-key fingerprint.
    """

    def __init__(
        self,
        config: SFTPConnectionConfig,
        *,
        paramiko_module: Optional[Any] = None,
    ) -> None:
        self.config = config
        self._paramiko_module = paramiko_module
        self._client: Optional[Any] = None
        self._sftp: Optional[Any] = None
        self.host_key_verified: bool = False

    @property
    def is_connected(self) -> bool:
        return self._client is not None and self._sftp is not None

    def __enter__(self) -> "ParamikoSFTPTransport":
        self.connect()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def connect(self) -> None:
        if self.is_connected:
            return

        if not self.config.known_hosts_path and not self.config.host_key_fingerprint:
            raise SFTPHostKeyMismatchError(
                "Strict SSH host-key verification requires known_hosts_path or host_key_fingerprint.",
                error_code="SFTP_HOST_KEY_NOT_CONFIGURED",
            )

        if not self.config.private_key_path and not self.config.password:
            raise SFTPConnectionError(
                "SFTP authentication requires private_key_path or password.",
                error_code="SFTP_AUTH_NOT_CONFIGURED",
            )

        if self.config.private_key_path and not Path(self.config.private_key_path).is_file():
            raise SFTPConnectionError(
                f"Configured SFTP private_key_path does not exist: {self.config.private_key_path}",
                error_code="SFTP_PRIVATE_KEY_MISSING",
            )

        if self.config.known_hosts_path and not Path(self.config.known_hosts_path).is_file():
            raise SFTPHostKeyMismatchError(
                f"Configured known_hosts file does not exist: {self.config.known_hosts_path}",
                error_code="SFTP_KNOWN_HOSTS_MISSING",
            )

        if self._paramiko_module is not None:
            paramiko = self._paramiko_module
        else:
            try:
                import paramiko  # type: ignore[import-not-found]
            except ImportError as exc:
                raise SFTPConnectionError(
                    "paramiko is not installed; outbound Paramiko SFTP transport is unavailable.",
                    error_code="SFTP_CLIENT_UNAVAILABLE",
                ) from exc

        client = paramiko.SSHClient()
        connect_started = time.monotonic()
        try:
            if self.config.known_hosts_path:
                kh_path = Path(self.config.known_hosts_path)
                if hasattr(paramiko, "HostKeys") and hasattr(client, "get_host_keys"):
                    _load_verified_paramiko_host_keys(
                        client,
                        paramiko,
                        known_hosts_path=kh_path,
                        host=self.config.host,
                        port=self.config.port,
                        expected_fingerprint=self.config.host_key_fingerprint,
                    )
                else:
                    client.load_host_keys(str(kh_path))
                client.set_missing_host_key_policy(paramiko.RejectPolicy())
            else:
                expected_fp = self.config.host_key_fingerprint or ""
                base_policy = getattr(paramiko, "MissingHostKeyPolicy", object)

                class _PinnedFingerprintPolicy(base_policy):  # type: ignore[valid-type, misc]
                    def missing_host_key(self_policy, _client: Any, hostname: str, key: Any) -> None:
                        if key is None or not hasattr(key, "asbytes"):
                            raise SFTPHostKeyMismatchError(
                                f"Server at {hostname} presented no verifiable SSH host key.",
                                error_code="SFTP_HOST_KEY_MISMATCH",
                            )
                        if not verify_host_key_fingerprint(expected_fp, key.asbytes()):
                            raise SFTPHostKeyMismatchError(
                                f"Pinned SHA-256 host-key fingerprint mismatch for {hostname}.",
                                error_code="SFTP_HOST_KEY_MISMATCH",
                            )

                client.set_missing_host_key_policy(_PinnedFingerprintPolicy())

            client.connect(
                hostname=self.config.host,
                port=self.config.port,
                username=self.config.username,
                password=self.config.password,
                key_filename=self.config.private_key_path,
                passphrase=self.config.private_key_passphrase,
                timeout=self.config.connect_timeout_seconds,
                banner_timeout=self.config.connect_timeout_seconds,
                auth_timeout=self.config.connect_timeout_seconds,
                look_for_keys=False,
                allow_agent=False,
            )

            transport = client.get_transport() if hasattr(client, "get_transport") else None
            if self.config.host_key_fingerprint:
                remote_key = transport.get_remote_server_key() if transport is not None else None
                if remote_key is None or not hasattr(remote_key, "asbytes"):
                    raise SFTPHostKeyMismatchError(
                        f"Unable to verify remote server host key for {self.config.host}:{self.config.port}.",
                        error_code="SFTP_HOST_KEY_MISMATCH",
                    )
                if not verify_host_key_fingerprint(self.config.host_key_fingerprint, remote_key.asbytes()):
                    raise SFTPHostKeyMismatchError(
                        f"Server host-key SHA-256 fingerprint mismatch for {self.config.host}:{self.config.port}.",
                        error_code="SFTP_HOST_KEY_MISMATCH",
                    )

            sftp = client.open_sftp()
            channel = sftp.get_channel() if hasattr(sftp, "get_channel") else None
            if channel is not None and hasattr(channel, "settimeout"):
                channel.settimeout(self.config.operation_timeout_seconds)

            self._client = client
            self._sftp = sftp
            self.host_key_verified = True
        except Exception as exc:
            connect_elapsed = time.monotonic() - connect_started
            active_transport = client.get_transport() if hasattr(client, "get_transport") else None
            transport_exc = (
                active_transport.get_exception()
                if active_transport is not None and hasattr(active_transport, "get_exception")
                else None
            )
            try:
                client.close()
            except Exception:
                pass
            self._client = None
            self._sftp = None
            self.host_key_verified = False
            classified = _classify_paramiko_error(exc, host=self.config.host, port=self.config.port)
            if classified.error_code == "SFTP_CONNECTION_FAILED":
                if transport_exc is not None:
                    inner_classified = _classify_paramiko_error(
                        transport_exc, host=self.config.host, port=self.config.port
                    )
                    if inner_classified.error_code == "SFTP_TIMEOUT":
                        raise inner_classified from exc
                lower_msg = str(exc).lower()
                if (
                    ("no existing session" in lower_msg or "error reading ssh protocol banner" in lower_msg)
                    and connect_elapsed >= self.config.connect_timeout_seconds * 0.9
                ):
                    raise SFTPConnectionError(
                        f"SFTP operation timed out connecting to {self.config.host}:{self.config.port}: {exc}",
                        error_code="SFTP_TIMEOUT",
                    ) from exc
            raise classified from exc

    def _require_sftp(self) -> Any:
        if self._sftp is None:
            raise SFTPConnectionError(
                "SFTP transport is not connected; call connect() first.",
                error_code="SFTP_NOT_CONNECTED",
            )
        return self._sftp

    def list_entries(self, remote_dir: str) -> Sequence[SFTPRemoteEntry]:
        sftp = self._require_sftp()
        norm_dir = _validate_remote_posix_path(remote_dir, allow_root=True)
        try:
            attrs = sftp.listdir_attr(norm_dir)
        except FileNotFoundError as exc:
            raise SFTPConnectionError(
                f"Remote SFTP directory does not exist: {norm_dir}",
                error_code="SFTP_REMOTE_DIR_NOT_FOUND",
            ) from exc
        except Exception as exc:
            raise _classify_paramiko_error(exc, host=self.config.host, port=self.config.port) from exc

        entries: List[SFTPRemoteEntry] = []
        for attr in attrs:
            name = getattr(attr, "filename", "")
            if not name or name in (".", ".."):
                continue
            item_path = _join_remote_posix_path(norm_dir, name)
            entries.append(_entry_from_sftp_attrs(name, item_path, attr))
        return entries

    def stat(self, remote_path: str) -> SFTPRemoteEntry:
        sftp = self._require_sftp()
        norm_path = _validate_remote_posix_path(remote_path, allow_root=False)
        filename = PurePosixPath(norm_path).name
        try:
            lstat_fn = getattr(sftp, "lstat", None)
            attr = lstat_fn(norm_path) if callable(lstat_fn) else sftp.stat(norm_path)
        except FileNotFoundError:
            raise
        except Exception as exc:
            raise _classify_paramiko_error(exc, host=self.config.host, port=self.config.port) from exc
        return _entry_from_sftp_attrs(filename, norm_path, attr)

    def read_bytes(self, remote_path: str, *, max_bytes: int) -> bytes:
        sftp = self._require_sftp()
        norm_path = _validate_remote_posix_path(remote_path, allow_root=False)
        cap = int(max_bytes)
        if cap < 1:
            raise SFTPInvalidFileError("max_bytes must be >= 1.", error_code="SFTP_CONFIG_INVALID")

        pre_stat = self.stat(norm_path)
        if pre_stat.is_symlink:
            raise SFTPInvalidFileError(
                f"Refusing to read symbolic link on SFTP server: {norm_path}",
                error_code="SFTP_SYMLINK_REJECTED",
            )
        if not pre_stat.is_regular_file:
            raise SFTPInvalidFileError(
                f"Refusing to read non-regular file on SFTP server: {norm_path}",
                error_code="SFTP_NON_REGULAR_FILE",
            )
        if pre_stat.size_bytes <= 0:
            raise SFTPIncompleteUploadError(
                f"Remote SFTP file is empty (0 bytes): {norm_path}",
                error_code="SFTP_ZERO_BYTE_FILE",
            )
        if pre_stat.size_bytes > cap:
            raise SFTPInvalidFileError(
                f"Remote SFTP file {norm_path} ({pre_stat.size_bytes} bytes) exceeds max_file_bytes ({cap}).",
                error_code="SFTP_FILE_TOO_LARGE",
            )

        chunks: List[bytes] = []
        total_read = 0
        try:
            with sftp.open(norm_path, "rb") as handle:
                while True:
                    chunk = handle.read(65536)
                    if not chunk:
                        break
                    total_read += len(chunk)
                    if total_read > cap:
                        raise SFTPInvalidFileError(
                            f"Streaming read for {norm_path} exceeded max_file_bytes ({cap}).",
                            error_code="SFTP_FILE_TOO_LARGE",
                        )
                    chunks.append(chunk)
        except SFTPAcquisitionError:
            raise
        except FileNotFoundError:
            raise
        except Exception as exc:
            raise _classify_paramiko_error(exc, host=self.config.host, port=self.config.port) from exc

        payload = b"".join(chunks)
        if len(payload) == 0:
            raise SFTPIncompleteUploadError(
                f"Remote SFTP file yielded 0 bytes during download: {norm_path}",
                error_code="SFTP_ZERO_BYTE_FILE",
            )
        if len(payload) != pre_stat.size_bytes:
            raise SFTPIncompleteUploadError(
                f"Remote SFTP file size changed during read ({pre_stat.size_bytes} -> {len(payload)} bytes): {norm_path}",
                error_code="SFTP_SIZE_CHANGED_DURING_READ",
            )

        post_stat = self.stat(norm_path)
        if post_stat.size_bytes != pre_stat.size_bytes or post_stat.mtime != pre_stat.mtime:
            raise SFTPIncompleteUploadError(
                f"Remote SFTP file modified during read: {norm_path}",
                error_code="SFTP_SIZE_CHANGED_DURING_READ",
            )
        return payload

    def close(self) -> None:
        if self._sftp is not None:
            try:
                self._sftp.close()
            except Exception:
                pass
            self._sftp = None
        if self._client is not None:
            try:
                self._client.close()
            except Exception:
                pass
            self._client = None
        self.host_key_verified = False


def _match_known_hosts_file(known_hosts_path: Path, host: str, port: int, server_key_bytes: bytes) -> None:
    """Verify `(host, port)` and `server_key_bytes` strictly against an OpenSSH known_hosts file."""
    if not known_hosts_path.is_file():
        raise SFTPHostKeyMismatchError(
            f"known_hosts file not found: {known_hosts_path}",
            error_code="SFTP_KNOWN_HOSTS_MISSING",
        )

    target_tokens = {f"[{host}]:{port}"}
    if port == 22:
        target_tokens.add(host)

    try:
        lines = known_hosts_path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise SFTPHostKeyMismatchError(
            f"Unable to read known_hosts file {known_hosts_path}: {exc}",
            error_code="SFTP_KNOWN_HOSTS_MISSING",
        ) from exc

    matched_host = False
    for raw_line in lines:
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        if parts[0].startswith("@") and len(parts) >= 4:
            marker = parts[0].lower()
            host_field, _algo, key_b64 = parts[1], parts[2], parts[3]
            if marker == "@revoked" and any(tok in target_tokens for tok in host_field.split(",")):
                raise SFTPHostKeyMismatchError(
                    f"Host key for {host}:{port} is marked @revoked in known_hosts.",
                    error_code="SFTP_HOST_KEY_REVOKED",
                )
            continue
        if len(parts) < 3:
            continue

        host_field, _algo, key_b64 = parts[0], parts[1], parts[2]
        entry_hosts = {h.strip() for h in host_field.split(",") if h.strip()}
        if not (entry_hosts & target_tokens):
            continue

        matched_host = True
        try:
            known_key_bytes = base64.b64decode(key_b64.encode("ascii"), validate=True)
        except Exception as exc:
            raise SFTPHostKeyMismatchError(
                f"Malformed host-key entry for {host}:{port} in known_hosts.",
                error_code="SFTP_HOST_KEY_MISMATCH",
            ) from exc

        expected_fp = compute_host_key_sha256_fingerprint(known_key_bytes)
        if verify_host_key_fingerprint(expected_fp, server_key_bytes):
            return

    if matched_host:
        raise SFTPHostKeyMismatchError(
            f"Server host key does not match known_hosts entry for {host}:{port}.",
            error_code="SFTP_HOST_KEY_MISMATCH",
        )
    raise SFTPHostKeyMismatchError(
        f"Host {host}:{port} not found in known_hosts (strict RejectPolicy).",
        error_code="SFTP_HOST_KEY_UNKNOWN",
    )


def format_openssh_known_hosts_line(
    host: str,
    port: int,
    server_key_bytes: bytes,
    *,
    key_type: str = "ssh-ed25519",
) -> str:
    """Format a valid OpenSSH known_hosts line for simulator and test fixtures."""
    host_token = host if port == 22 else f"[{host}]:{port}"
    encoded = base64.b64encode(server_key_bytes).decode("ascii")
    return f"{host_token} {key_type} {encoded}"


class LocalSFTPSimulatorTransport:
    """Isolated read-only local filesystem SFTP simulator implementing `SFTPTransportProtocol`.

    Supports simulated host-key verification (known_hosts & pinned SHA-256 fingerprint),
    simulated connection/auth failures, dynamic size/mtime sequences for incomplete-upload tests,
    symlink/non-regular entry simulation (safe on unprivileged Windows), and read-time growth checks.
    Never modifies any file under `root_dir`.
    """

    def __init__(
        self,
        root_dir: Path | str,
        config: SFTPConnectionConfig,
        *,
        server_host_key_bytes: bytes = b"eureka-simulated-sftp-host-key-ed25519-v1",
        expected_username: Optional[str] = None,
        expected_password: Optional[str] = None,
        simulated_connect_error: Optional[Exception | str] = None,
        dynamic_stat_sequences: Optional[Mapping[str, Sequence[Tuple[int, float]]]] = None,
        simulated_symlinks: Optional[Iterable[str]] = None,
        simulated_non_regular: Optional[Iterable[str]] = None,
        simulated_read_size_mismatch_paths: Optional[Mapping[str, bytes] | Iterable[str]] = None,
    ) -> None:
        self.root_dir = Path(root_dir).resolve()
        self.config = config
        self.server_host_key_bytes = bytes(server_host_key_bytes)
        self.server_host_key_fingerprint = compute_host_key_sha256_fingerprint(self.server_host_key_bytes)
        self.expected_username = expected_username
        self.expected_password = expected_password
        self.simulated_connect_error = simulated_connect_error

        self._dynamic_stat_sequences: Dict[str, List[Tuple[int, float]]] = {
            _validate_remote_posix_path(k, allow_root=False): list(v)
            for k, v in (dynamic_stat_sequences or {}).items()
        }
        self._simulated_symlinks: Set[str] = {
            _validate_remote_posix_path(p, allow_root=False) for p in (simulated_symlinks or ())
        }
        self._simulated_non_regular: Set[str] = {
            _validate_remote_posix_path(p, allow_root=False) for p in (simulated_non_regular or ())
        }
        if isinstance(simulated_read_size_mismatch_paths, Mapping):
            self._read_mismatch_overrides: Dict[str, Optional[bytes]] = {
                _validate_remote_posix_path(k, allow_root=False): bytes(v)
                for k, v in simulated_read_size_mismatch_paths.items()
            }
        else:
            self._read_mismatch_overrides = {
                _validate_remote_posix_path(p, allow_root=False): None
                for p in (simulated_read_size_mismatch_paths or ())
            }

        self._connected: bool = False
        self.host_key_verified: bool = False
        self.connect_calls: int = 0
        self.read_paths: List[str] = []

    @property
    def is_connected(self) -> bool:
        return self._connected

    def __enter__(self) -> "LocalSFTPSimulatorTransport":
        self.connect()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def _raise_simulated_connect_error(self) -> None:
        err = self.simulated_connect_error
        if err is None:
            return
        if isinstance(err, SFTPAcquisitionError):
            raise err
        if isinstance(err, TimeoutError):
            raise SFTPConnectionError(
                f"Simulated SFTP connection timeout to {self.config.host}:{self.config.port}.",
                error_code="SFTP_TIMEOUT",
            ) from err
        if isinstance(err, Exception):
            raise _classify_paramiko_error(err, host=self.config.host, port=self.config.port) from err
        mode = str(err).strip().lower()
        if mode == "timeout":
            raise SFTPConnectionError(
                f"Simulated SFTP connect timeout for {self.config.host}:{self.config.port}.",
                error_code="SFTP_TIMEOUT",
            )
        if mode == "auth_failed":
            raise SFTPConnectionError(
                f"Simulated SFTP authentication failure for {self.config.host}:{self.config.port}.",
                error_code="SFTP_AUTH_FAILED",
            )
        if mode == "host_key_mismatch":
            raise SFTPHostKeyMismatchError(
                f"Simulated SSH host key mismatch for {self.config.host}:{self.config.port}.",
                error_code="SFTP_HOST_KEY_MISMATCH",
            )
        raise SFTPConnectionError(
            f"Simulated SFTP connection failure ({mode}) for {self.config.host}:{self.config.port}.",
            error_code="SFTP_CONNECTION_FAILED",
        )

    def connect(self) -> None:
        self.connect_calls += 1
        self.host_key_verified = False
        self._connected = False

        if self.simulated_connect_error is not None and not (
            isinstance(self.simulated_connect_error, str)
            and self.simulated_connect_error.strip().lower() == "auth_failed"
        ):
            self._raise_simulated_connect_error()

        # 1. Strict host-key verification (never blind trust)
        if not self.config.known_hosts_path and not self.config.host_key_fingerprint:
            raise SFTPHostKeyMismatchError(
                "Strict SSH host-key verification requires known_hosts_path or host_key_fingerprint.",
                error_code="SFTP_HOST_KEY_NOT_CONFIGURED",
            )

        if self.config.known_hosts_path:
            _match_known_hosts_file(
                Path(self.config.known_hosts_path),
                self.config.host,
                self.config.port,
                self.server_host_key_bytes,
            )

        if self.config.host_key_fingerprint:
            if not verify_host_key_fingerprint(self.config.host_key_fingerprint, self.server_host_key_bytes):
                raise SFTPHostKeyMismatchError(
                    f"Server host-key SHA-256 fingerprint mismatch for {self.config.host}:{self.config.port}.",
                    error_code="SFTP_HOST_KEY_MISMATCH",
                )

        # 2. Authentication checks
        if isinstance(self.simulated_connect_error, str) and self.simulated_connect_error.strip().lower() == "auth_failed":
            self._raise_simulated_connect_error()

        if not self.config.private_key_path and not self.config.password:
            raise SFTPConnectionError(
                "SFTP authentication requires private_key_path or password.",
                error_code="SFTP_AUTH_NOT_CONFIGURED",
            )
        if self.config.private_key_path and not Path(self.config.private_key_path).is_file():
            raise SFTPConnectionError(
                f"Configured SFTP private_key_path does not exist: {self.config.private_key_path}",
                error_code="SFTP_PRIVATE_KEY_MISSING",
            )
        if self.expected_username is not None and self.config.username != self.expected_username:
            raise SFTPConnectionError(
                f"Simulated SFTP authentication failed for {self.config.host}:{self.config.port}.",
                error_code="SFTP_AUTH_FAILED",
            )
        if self.expected_password is not None and self.config.password != self.expected_password:
            raise SFTPConnectionError(
                f"Simulated SFTP authentication failed for {self.config.host}:{self.config.port}.",
                error_code="SFTP_AUTH_FAILED",
            )

        self.host_key_verified = True
        self._connected = True

    def _require_connected(self) -> None:
        if not self._connected:
            raise SFTPConnectionError(
                "Simulator SFTP transport is not connected; call connect() first.",
                error_code="SFTP_NOT_CONNECTED",
            )

    def _resolve_local_path(self, remote_path: str, *, allow_root: bool) -> Tuple[str, Path]:
        norm_remote = _validate_remote_posix_path(remote_path, allow_root=allow_root)
        rel = norm_remote.lstrip("/")
        target = self.root_dir / rel if rel else self.root_dir
        # Check parent directory containment without following a leaf symlink
        parent_resolved = target.parent.resolve() if rel else self.root_dir
        if not (parent_resolved == self.root_dir or parent_resolved.is_relative_to(self.root_dir)):
            raise SFTPInvalidFileError(
                f"Remote SFTP path escapes simulator root: {remote_path!r}",
                error_code="SFTP_UNSAFE_PATH",
            )
        return norm_remote, target

    def _build_entry(self, norm_remote: str, fs_path: Path, *, advance_dynamic: bool) -> SFTPRemoteEntry:
        try:
            st = os.lstat(fs_path)
        except FileNotFoundError:
            raise
        is_symlink = norm_remote in self._simulated_symlinks or bool(stat_module.S_ISLNK(st.st_mode))
        is_non_regular = norm_remote in self._simulated_non_regular
        is_regular = bool(stat_module.S_ISREG(st.st_mode) and not is_symlink and not is_non_regular)

        size_bytes = int(st.st_size)
        mtime = float(st.st_mtime)
        if advance_dynamic and norm_remote in self._dynamic_stat_sequences:
            seq = self._dynamic_stat_sequences[norm_remote]
            if seq:
                if len(seq) > 1:
                    size_bytes, mtime = seq.pop(0)
                else:
                    size_bytes, mtime = seq[0]

        return SFTPRemoteEntry(
            filename=PurePosixPath(norm_remote).name or "/",
            remote_path=norm_remote,
            size_bytes=int(size_bytes),
            mtime=float(mtime),
            is_regular_file=is_regular,
            is_symlink=is_symlink,
            permissions=stat_module.S_IMODE(st.st_mode),
        )

    def list_entries(self, remote_dir: str) -> Sequence[SFTPRemoteEntry]:
        self._require_connected()
        norm_dir, dir_path = self._resolve_local_path(remote_dir, allow_root=True)
        if not dir_path.exists() or not dir_path.is_dir():
            raise SFTPConnectionError(
                f"Remote SFTP directory not found: {norm_dir}",
                error_code="SFTP_REMOTE_DIR_NOT_FOUND",
            )

        entries: List[SFTPRemoteEntry] = []
        for child in sorted(dir_path.iterdir(), key=lambda p: p.name):
            child_remote = _join_remote_posix_path(norm_dir, child.name)
            entries.append(self._build_entry(child_remote, child, advance_dynamic=False))
        return entries

    def stat(self, remote_path: str) -> SFTPRemoteEntry:
        self._require_connected()
        norm_remote, fs_path = self._resolve_local_path(remote_path, allow_root=False)
        return self._build_entry(norm_remote, fs_path, advance_dynamic=True)

    def read_bytes(self, remote_path: str, *, max_bytes: int) -> bytes:
        self._require_connected()
        cap = int(max_bytes)
        if cap < 1:
            raise SFTPInvalidFileError("max_bytes must be >= 1.", error_code="SFTP_CONFIG_INVALID")

        norm_remote, fs_path = self._resolve_local_path(remote_path, allow_root=False)
        st_before = os.lstat(fs_path)
        is_symlink = norm_remote in self._simulated_symlinks or bool(stat_module.S_ISLNK(st_before.st_mode))
        is_non_regular = norm_remote in self._simulated_non_regular
        if is_symlink:
            raise SFTPInvalidFileError(
                f"Refusing to read symbolic link on SFTP server: {norm_remote}",
                error_code="SFTP_SYMLINK_REJECTED",
            )
        if is_non_regular or not stat_module.S_ISREG(st_before.st_mode):
            raise SFTPInvalidFileError(
                f"Refusing to read non-regular file on SFTP server: {norm_remote}",
                error_code="SFTP_NON_REGULAR_FILE",
            )
        if st_before.st_size <= 0:
            raise SFTPIncompleteUploadError(
                f"Remote SFTP file is empty (0 bytes): {norm_remote}",
                error_code="SFTP_ZERO_BYTE_FILE",
            )
        if st_before.st_size > cap:
            raise SFTPInvalidFileError(
                f"Remote SFTP file {norm_remote} ({st_before.st_size} bytes) exceeds max_file_bytes ({cap}).",
                error_code="SFTP_FILE_TOO_LARGE",
            )

        if norm_remote in self._read_mismatch_overrides:
            override = self._read_mismatch_overrides[norm_remote]
            if override is None or len(override) != st_before.st_size:
                raise SFTPIncompleteUploadError(
                    f"Simulated size change while reading {norm_remote}.",
                    error_code="SFTP_SIZE_CHANGED_DURING_READ",
                )

        chunks: List[bytes] = []
        total_read = 0
        with open(fs_path, "rb") as handle:
            while True:
                chunk = handle.read(65536)
                if not chunk:
                    break
                total_read += len(chunk)
                if total_read > cap:
                    raise SFTPInvalidFileError(
                        f"Streaming read for {norm_remote} exceeded max_file_bytes ({cap}).",
                        error_code="SFTP_FILE_TOO_LARGE",
                    )
                chunks.append(chunk)

        payload = b"".join(chunks)
        st_after = os.lstat(fs_path)
        if (
            len(payload) != st_before.st_size
            or st_after.st_size != st_before.st_size
            or st_after.st_mtime != st_before.st_mtime
        ):
            raise SFTPIncompleteUploadError(
                f"Remote SFTP file changed during read: {norm_remote}",
                error_code="SFTP_SIZE_CHANGED_DURING_READ",
            )
        self.read_paths.append(norm_remote)
        return payload

    def close(self) -> None:
        self._connected = False
        self.host_key_verified = False


# ---------------------------------------------------------------------------
# Documented Simulator Naming / Manifest Convention Parser
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ResolvedRemoteEditionMetadata:
    """Validated publication/edition metadata parsed from sidecar manifest or deterministic filename."""

    publication_code: str
    publication_name: str
    edition_code: str
    publish_date: date
    expected_sha256: Optional[str] = None
    manifest_source_reference: Optional[str] = None
    extra_metadata: Dict[str, Any] = field(default_factory=dict)
    manifest_used: bool = False
    sha256_sidecar_used: bool = False


def _parse_strict_iso_date(raw_date: Any, *, error_code: str) -> date:
    if not isinstance(raw_date, str):
        raise SFTPInvalidFileError("publish_date must be a YYYY-MM-DD string.", error_code=error_code)
    cleaned = raw_date.strip()
    if len(cleaned) != 10 or cleaned[4] != "-" or cleaned[7] != "-":
        raise SFTPInvalidFileError(
            f"publish_date must strictly match YYYY-MM-DD, got {raw_date!r}.",
            error_code=error_code,
        )
    try:
        return date.fromisoformat(cleaned)
    except ValueError as exc:
        raise SFTPInvalidFileError(
            f"Invalid calendar publish_date {raw_date!r}: {exc}",
            error_code=error_code,
        ) from exc


def _parse_manifest_sidecar(raw_bytes: bytes, *, filename: str) -> ResolvedRemoteEditionMetadata:
    try:
        data = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SFTPInvalidFileError(
            f"Invalid UTF-8/JSON in manifest sidecar for {filename!r}: {exc}",
            error_code="SFTP_INVALID_MANIFEST",
        ) from exc

    if not isinstance(data, dict):
        raise SFTPInvalidFileError(
            f"Manifest sidecar for {filename!r} must decode to a JSON object.",
            error_code="SFTP_INVALID_MANIFEST",
        )

    pub_code_raw = data.get("publication_code")
    pub_name_raw = data.get("publication_name")
    ed_code_raw = data.get("edition_code")
    pub_date_raw = data.get("publish_date")

    if not isinstance(pub_code_raw, str) or not CODE_SLUG_RE.match(pub_code_raw.strip().lower()):
        raise SFTPInvalidFileError(
            f"Invalid or missing 'publication_code' in manifest for {filename!r}.",
            error_code="SFTP_INVALID_MANIFEST",
        )
    if not isinstance(pub_name_raw, str) or not pub_name_raw.strip():
        raise SFTPInvalidFileError(
            f"Invalid or missing 'publication_name' in manifest for {filename!r}.",
            error_code="SFTP_INVALID_MANIFEST",
        )
    if not isinstance(ed_code_raw, str) or not CODE_SLUG_RE.match(ed_code_raw.strip().lower()):
        raise SFTPInvalidFileError(
            f"Invalid or missing 'edition_code' in manifest for {filename!r}.",
            error_code="SFTP_INVALID_MANIFEST",
        )

    pub_date = _parse_strict_iso_date(pub_date_raw, error_code="SFTP_INVALID_MANIFEST")

    expected_sha: Optional[str] = None
    if data.get("sha256") is not None:
        if not isinstance(data["sha256"], str) or not SHA256_RE.match(data["sha256"].strip().lower()):
            raise SFTPInvalidFileError(
                f"Invalid 'sha256' field in manifest for {filename!r}.",
                error_code="SFTP_INVALID_MANIFEST",
            )
        expected_sha = data["sha256"].strip().lower()

    manifest_source_ref: Optional[str] = None
    if data.get("source_reference") is not None:
        if not isinstance(data["source_reference"], str) or not data["source_reference"].strip():
            raise SFTPInvalidFileError(
                f"Invalid 'source_reference' field in manifest for {filename!r}.",
                error_code="SFTP_INVALID_MANIFEST",
            )
        manifest_source_ref = data["source_reference"].strip()

    extra_meta = data.get("metadata")
    if extra_meta is None:
        extra_dict: Dict[str, Any] = {}
    elif isinstance(extra_meta, dict):
        extra_dict = dict(extra_meta)
    else:
        raise SFTPInvalidFileError(
            f"Manifest 'metadata' field for {filename!r} must be a JSON object when provided.",
            error_code="SFTP_INVALID_MANIFEST",
        )

    return ResolvedRemoteEditionMetadata(
        publication_code=pub_code_raw.strip().lower(),
        publication_name=pub_name_raw.strip(),
        edition_code=ed_code_raw.strip().lower(),
        publish_date=pub_date,
        expected_sha256=expected_sha,
        manifest_source_reference=manifest_source_ref,
        extra_metadata=extra_dict,
        manifest_used=True,
    )


def _parse_deterministic_simulator_filename(safe_filename: str) -> ResolvedRemoteEditionMetadata:
    """Parse `<publication_code>__<edition_code>__<YYYY-MM-DD>.(pdf|zip)` strictly without guessing."""
    stem = PurePosixPath(safe_filename).stem
    parts = stem.split("__")
    if len(parts) != 3:
        raise SFTPInvalidFileError(
            f"Missing manifest sidecar and filename {safe_filename!r} does not follow "
            "`<publication_code>__<edition_code>__<YYYY-MM-DD>.(pdf|zip)`; refusing to guess edition metadata.",
            error_code="AMBIGUOUS_EDITION_METADATA",
        )

    pub_raw, ed_raw, date_raw = parts
    pub_code = pub_raw.strip().lower()
    ed_code = ed_raw.strip().lower()
    if not CODE_SLUG_RE.match(pub_code) or not CODE_SLUG_RE.match(ed_code):
        raise SFTPInvalidFileError(
            f"Ambiguous or invalid publication/edition slug in filename {safe_filename!r}.",
            error_code="AMBIGUOUS_EDITION_METADATA",
        )

    pub_date = _parse_strict_iso_date(date_raw, error_code="AMBIGUOUS_EDITION_METADATA")
    pub_name = pub_code.replace("_", " ").replace("-", " ").title()
    return ResolvedRemoteEditionMetadata(
        publication_code=pub_code,
        publication_name=pub_name,
        edition_code=ed_code,
        publish_date=pub_date,
        manifest_used=False,
    )


def _parse_sha256_sidecar(raw_bytes: bytes, *, target_filename: str) -> str:
    try:
        text = raw_bytes.decode("utf-8").strip()
    except UnicodeDecodeError as exc:
        raise SFTPInvalidFileError(
            f"Invalid UTF-8 in SHA-256 sidecar for {target_filename!r}.",
            error_code="SFTP_INVALID_SHA256_SIDECAR",
        ) from exc

    tokens = text.split()
    if not tokens:
        raise SFTPInvalidFileError(
            f"Empty SHA-256 sidecar for {target_filename!r}.",
            error_code="SFTP_INVALID_SHA256_SIDECAR",
        )
    digest = tokens[0].strip().lower()
    if not SHA256_RE.match(digest):
        raise SFTPInvalidFileError(
            f"Malformed SHA-256 digest in sidecar for {target_filename!r}.",
            error_code="SFTP_INVALID_SHA256_SIDECAR",
        )
    if len(tokens) >= 2:
        listed_name = PurePosixPath(tokens[1].lstrip("*")).name
        if listed_name != target_filename:
            raise SFTPInvalidFileError(
                f"SHA-256 sidecar filename {listed_name!r} does not match target {target_filename!r}.",
                error_code="SFTP_INVALID_SHA256_SIDECAR",
            )
    return digest


# ---------------------------------------------------------------------------
# Pull-Only SFTP Adapter & Bounded Poll Entry Point
# ---------------------------------------------------------------------------


def _is_companion_sidecar(filename: str) -> bool:
    lower = (filename or "").lower()
    return lower.endswith(MANIFEST_SIDECAR_SUFFIX) or lower.endswith(SHA256_SIDECAR_SUFFIX)


def _sidecar_exists(
    transport: SFTPTransportProtocol,
    sidecar_path: str,
    sidecar_name: str,
    available_entries: Optional[Mapping[str, SFTPRemoteEntry]],
) -> bool:
    if available_entries is not None:
        return sidecar_name in available_entries
    try:
        entry = transport.stat(sidecar_path)
        return entry.is_regular_file and not entry.is_symlink
    except FileNotFoundError:
        return False


class SFTPPullAdapter(BaseNewspaperAdapter):
    """Outbound pull-only SFTP acquisition adapter normalizing files via DirectUploadAdapter."""

    adapter_name = "sftp_pull"
    source_type = "sftp_pull"

    def __init__(
        self,
        config: SFTPConnectionConfig,
        *,
        upload_adapter: Optional[DirectUploadAdapter] = None,
        sleep_fn: Optional[Callable[[float], None]] = None,
    ) -> None:
        self.config = config
        self.upload_adapter = upload_adapter or DirectUploadAdapter(
            max_upload_bytes=config.max_file_bytes,
            custom_pdf_page_counter=config.custom_pdf_page_counter,
        )
        self.sleep_fn = sleep_fn or time.sleep

    def _validate_entry_metadata(self, entry: SFTPRemoteEntry) -> Tuple[str, str]:
        if entry.is_symlink:
            raise SFTPInvalidFileError(
                f"Symbolic link rejected on SFTP source: {entry.remote_path}",
                error_code="SFTP_SYMLINK_REJECTED",
            )
        if not entry.is_regular_file:
            raise SFTPInvalidFileError(
                f"Non-regular file rejected on SFTP source: {entry.remote_path}",
                error_code="SFTP_NON_REGULAR_FILE",
            )

        try:
            safe_filename, ext = sanitize_upload_filename(
                entry.filename,
                allowed_extensions=set(self.config.allowed_extensions),
            )
        except PackageValidationError as exc:
            msg = str(exc)
            code = (
                "SFTP_DISALLOWED_EXTENSION"
                if "Disallowed file extension" in msg
                else "SFTP_UNSAFE_FILENAME"
            )
            raise SFTPInvalidFileError(msg, error_code=code) from exc

        if entry.size_bytes <= 0:
            raise SFTPIncompleteUploadError(
                f"Remote SFTP file is empty (0 bytes): {entry.remote_path}",
                error_code="SFTP_ZERO_BYTE_FILE",
            )
        if entry.size_bytes > self.config.max_file_bytes:
            raise SFTPInvalidFileError(
                f"Remote SFTP file {entry.remote_path} ({entry.size_bytes} bytes) exceeds "
                f"max_file_bytes ({self.config.max_file_bytes}).",
                error_code="SFTP_FILE_TOO_LARGE",
            )
        return safe_filename, ext

    def _resolve_edition_metadata(
        self,
        *,
        transport: SFTPTransportProtocol,
        remote_path: str,
        raw_filename: str,
        safe_filename: str,
        available_entries: Optional[Mapping[str, SFTPRemoteEntry]],
    ) -> ResolvedRemoteEditionMetadata:
        remote_dir = str(PurePosixPath(remote_path).parent)
        manifest_name = f"{raw_filename}{MANIFEST_SIDECAR_SUFFIX}"
        sha_name = f"{raw_filename}{SHA256_SIDECAR_SUFFIX}"
        manifest_path = _join_remote_posix_path(remote_dir, manifest_name)
        sha_path = _join_remote_posix_path(remote_dir, sha_name)

        if _sidecar_exists(transport, manifest_path, manifest_name, available_entries):
            manifest_bytes = transport.read_bytes(manifest_path, max_bytes=MAX_SIDECAR_BYTES)
            resolved = _parse_manifest_sidecar(manifest_bytes, filename=raw_filename)
        else:
            resolved = _parse_deterministic_simulator_filename(safe_filename)

        sha_sidecar_digest: Optional[str] = None
        if _sidecar_exists(transport, sha_path, sha_name, available_entries):
            sha_bytes = transport.read_bytes(sha_path, max_bytes=4096)
            sha_sidecar_digest = _parse_sha256_sidecar(sha_bytes, target_filename=raw_filename)

        if (
            resolved.expected_sha256 is not None
            and sha_sidecar_digest is not None
            and resolved.expected_sha256 != sha_sidecar_digest
        ):
            raise SFTPInvalidFileError(
                f"Conflicting SHA-256 digests between manifest ({resolved.expected_sha256}) "
                f"and .sha256 sidecar ({sha_sidecar_digest}) for {raw_filename!r}.",
                error_code="SFTP_SHA256_MISMATCH",
            )

        final_sha = resolved.expected_sha256 or sha_sidecar_digest
        return replace(
            resolved,
            expected_sha256=final_sha,
            sha256_sidecar_used=sha_sidecar_digest is not None,
        )

    def acquire(
        self,
        *,
        transport: SFTPTransportProtocol,
        remote_path: str,
        now: Optional[datetime] = None,
        available_entries: Optional[Mapping[str, SFTPRemoteEntry]] = None,
        manage_connection: bool = False,
    ) -> EditionBundle:
        """Verify stability, pull one remote PDF/ZIP package read-only, and normalize into EditionBundle."""
        norm_path = _validate_remote_posix_path(remote_path, allow_root=False)
        raw_filename = PurePosixPath(norm_path).name

        if raw_filename.lower().endswith(self.config.ignore_suffixes):
            raise SFTPIncompleteUploadError(
                f"Skipping incomplete transfer marker file: {raw_filename!r}",
                error_code="SFTP_INCOMPLETE_MARKER",
            )

        if manage_connection:
            transport.connect()
        try:
            try:
                stat1 = transport.stat(norm_path)
            except FileNotFoundError as exc:
                raise SFTPInvalidFileError(
                    f"Remote SFTP file not found: {norm_path}",
                    error_code="SFTP_REMOTE_FILE_NOT_FOUND",
                ) from exc

            safe_filename, _ext = self._validate_entry_metadata(stat1)

            now_ts = (now or datetime.now(timezone.utc)).timestamp()
            file_age = now_ts - stat1.mtime
            if file_age < self.config.min_file_stability_seconds:
                raise SFTPIncompleteUploadError(
                    f"Remote file {norm_path} modified {file_age:.2f}s ago; "
                    f"inside quiet window ({self.config.min_file_stability_seconds:.2f}s).",
                    error_code="SFTP_FILE_TOO_RECENT",
                )

            if self.config.stability_recheck_delay_seconds > 0:
                self.sleep_fn(self.config.stability_recheck_delay_seconds)

            try:
                stat2 = transport.stat(norm_path)
            except FileNotFoundError as exc:
                raise SFTPIncompleteUploadError(
                    f"Remote SFTP file vanished during stability recheck: {norm_path}",
                    error_code="SFTP_FILE_UNSTABLE",
                ) from exc

            self._validate_entry_metadata(stat2)
            if stat2.size_bytes != stat1.size_bytes or stat2.mtime != stat1.mtime:
                raise SFTPIncompleteUploadError(
                    f"Remote file {norm_path} changed during stability probe "
                    f"(size {stat1.size_bytes}->{stat2.size_bytes}, mtime {stat1.mtime}->{stat2.mtime}).",
                    error_code="SFTP_FILE_UNSTABLE",
                )

            edition_meta = self._resolve_edition_metadata(
                transport=transport,
                remote_path=norm_path,
                raw_filename=raw_filename,
                safe_filename=safe_filename,
                available_entries=available_entries,
            )

            payload = transport.read_bytes(norm_path, max_bytes=self.config.max_file_bytes)
            if len(payload) == 0:
                raise SFTPIncompleteUploadError(
                    f"Remote SFTP file downloaded as 0 bytes: {norm_path}",
                    error_code="SFTP_ZERO_BYTE_FILE",
                )
            if len(payload) != stat2.size_bytes:
                raise SFTPIncompleteUploadError(
                    f"Remote SFTP file byte length changed during download "
                    f"({stat2.size_bytes} -> {len(payload)} bytes): {norm_path}",
                    error_code="SFTP_SIZE_CHANGED_DURING_READ",
                )

            try:
                stat3 = transport.stat(norm_path)
            except FileNotFoundError as exc:
                raise SFTPIncompleteUploadError(
                    f"Remote SFTP file vanished during download: {norm_path}",
                    error_code="SFTP_SIZE_CHANGED_DURING_READ",
                ) from exc

            if stat3.size_bytes != stat2.size_bytes or stat3.mtime != stat2.mtime:
                raise SFTPIncompleteUploadError(
                    f"Remote SFTP file modified during download: {norm_path}",
                    error_code="SFTP_SIZE_CHANGED_DURING_READ",
                )

            source_uri = f"sftp://{self.config.host}:{self.config.port}{norm_path}"
            try:
                direct_bundle = self.upload_adapter.acquire(
                    publication_code=edition_meta.publication_code,
                    publication_name=edition_meta.publication_name,
                    edition_code=edition_meta.edition_code,
                    publish_date=edition_meta.publish_date,
                    filename=safe_filename,
                    payload=payload,
                    source_reference=source_uri,
                    expected_sha256=edition_meta.expected_sha256,
                    metadata=edition_meta.extra_metadata,
                )
            except PackageValidationError as exc:
                err_code = (
                    "SFTP_SHA256_MISMATCH"
                    if "SHA-256 mismatch" in str(exc)
                    else "SFTP_INVALID_PACKAGE"
                )
                raise SFTPInvalidFileError(str(exc), error_code=err_code) from exc

            enriched_meta: Dict[str, Any] = dict(direct_bundle.metadata)
            if edition_meta.manifest_source_reference is not None:
                enriched_meta["manifest_source_reference"] = edition_meta.manifest_source_reference
            enriched_meta.update(
                {
                    "adapter_name": self.adapter_name,
                    "sftp_host": self.config.host,
                    "sftp_port": self.config.port,
                    "remote_path": norm_path,
                    "remote_size_bytes": stat2.size_bytes,
                    "remote_mtime": stat2.mtime,
                    "host_key_verified": bool(getattr(transport, "host_key_verified", False)),
                    "manifest_used": edition_meta.manifest_used,
                    "sha256_sidecar_used": edition_meta.sha256_sidecar_used,
                }
            )

            return replace(
                direct_bundle,
                source_type=self.source_type,
                source_reference=source_uri,
                metadata=enriched_meta,
            )
        finally:
            if manage_connection:
                transport.close()


@dataclass(frozen=True)
class SFTPPollError:
    """Structured per-file error recorded during bounded SFTP polling."""

    filename: str
    remote_path: str
    error_code: str
    message: str


@dataclass(frozen=True)
class SFTPPollFileOutcome:
    """Structured per-file outcome recorded during bounded SFTP polling."""

    filename: str
    remote_path: str
    status: str  # "acquired" | "deduplicated" | "skipped_incomplete" | "failed"
    error_code: Optional[str] = None
    error_message: Optional[str] = None
    acquisition_outcome: Optional[AcquisitionOutcome] = None


@dataclass(frozen=True)
class SFTPPollSummary:
    """Bounded summary returned by `poll_sftp_feed(...)`."""

    status: str  # "ok" | "disabled"
    acquired_count: int = 0
    deduplicated_count: int = 0
    skipped_incomplete_count: int = 0
    failed_count: int = 0
    inspected_count: int = 0
    total_candidates: int = 0
    outcomes: Tuple[SFTPPollFileOutcome, ...] = ()
    errors: Tuple[SFTPPollError, ...] = ()
    disabled_reason: Optional[str] = None


def poll_sftp_feed(
    session: Optional[Session],
    storage: Optional[LocalNewspaperStorage],
    config: Optional[SFTPConnectionConfig] = None,
    acquisition_service: Optional[NewspaperAcquisitionService] = None,
    transport: Optional[SFTPTransportProtocol] = None,
    settings: Optional[Settings] = None,
    now: Optional[datetime] = None,
    *,
    sleep_fn: Optional[Callable[[float], None]] = None,
) -> SFTPPollSummary:
    """Bounded scheduler-compatible outbound SFTP polling entrypoint (fail-closed by default).

    Enforces BOTH `NEWSPAPER_PIPELINE_ENABLED=True` AND `NEWSPAPER_SFTP_ENABLED=True` before
    connecting to any remote host. Connects read-only, bounds inspections to
    `config.max_files_per_poll`, isolates per-file errors, and registers valid editions via
    `NewspaperAcquisitionService.register_bundle()`.
    """
    cfg = settings or get_settings()
    if not cfg.NEWSPAPER_PIPELINE_ENABLED:
        return SFTPPollSummary(
            status="disabled",
            disabled_reason="NEWSPAPER_PIPELINE_ENABLED=false",
        )
    if not cfg.NEWSPAPER_SFTP_ENABLED:
        return SFTPPollSummary(
            status="disabled",
            disabled_reason="NEWSPAPER_SFTP_ENABLED=false",
        )

    require_newspaper_pipeline_enabled(cfg)
    if session is None:
        raise SFTPAcquisitionError(
            "An active SQLAlchemy Session is required when SFTP polling is enabled.",
            error_code="SFTP_SESSION_REQUIRED",
        )

    resolved_config = config or SFTPConnectionConfig.from_settings(cfg)
    resolved_storage = storage or LocalNewspaperStorage.from_settings(cfg, require_feature_enabled=True)
    resolved_service = acquisition_service or NewspaperAcquisitionService(settings=cfg)
    resolved_transport = transport or ParamikoSFTPTransport(resolved_config)
    adapter = SFTPPullAdapter(resolved_config, sleep_fn=sleep_fn)
    poll_now = now or datetime.now(timezone.utc)

    acquired_count = 0
    deduplicated_count = 0
    skipped_incomplete_count = 0
    failed_count = 0
    outcomes: List[SFTPPollFileOutcome] = []
    errors: List[SFTPPollError] = []

    resolved_transport.connect()
    try:
        all_entries = list(resolved_transport.list_entries(resolved_config.remote_dir))
        entries_by_name: Dict[str, SFTPRemoteEntry] = {
            entry.filename: entry
            for entry in all_entries
            if entry.filename and entry.filename not in (".", "..")
        }
        candidates = sorted(
            (
                entry
                for entry in entries_by_name.values()
                if not _is_companion_sidecar(entry.filename)
            ),
            key=lambda e: (e.filename.lower(), e.remote_path),
        )
        bounded_candidates = candidates[: resolved_config.max_files_per_poll]

        for entry in bounded_candidates:
            try:
                bundle = adapter.acquire(
                    transport=resolved_transport,
                    remote_path=entry.remote_path,
                    now=poll_now,
                    available_entries=entries_by_name,
                    manage_connection=False,
                )
                with session.begin_nested():
                    acq_outcome = resolved_service.register_bundle(
                        session,
                        resolved_storage,
                        bundle,
                    )
                if acq_outcome.deduplicated:
                    deduplicated_count += 1
                    outcomes.append(
                        SFTPPollFileOutcome(
                            filename=entry.filename,
                            remote_path=entry.remote_path,
                            status="deduplicated",
                            acquisition_outcome=acq_outcome,
                        )
                    )
                else:
                    acquired_count += 1
                    outcomes.append(
                        SFTPPollFileOutcome(
                            filename=entry.filename,
                            remote_path=entry.remote_path,
                            status="acquired",
                            acquisition_outcome=acq_outcome,
                        )
                    )
            except SFTPIncompleteUploadError as exc:
                skipped_incomplete_count += 1
                outcomes.append(
                    SFTPPollFileOutcome(
                        filename=entry.filename,
                        remote_path=entry.remote_path,
                        status="skipped_incomplete",
                        error_code=exc.error_code,
                        error_message=str(exc),
                    )
                )
            except SFTPAcquisitionError as exc:
                failed_count += 1
                logger.warning(
                    "SFTP file rejected (%s) for remote_path=%s: %s",
                    exc.error_code,
                    entry.remote_path,
                    exc,
                )
                outcomes.append(
                    SFTPPollFileOutcome(
                        filename=entry.filename,
                        remote_path=entry.remote_path,
                        status="failed",
                        error_code=exc.error_code,
                        error_message=str(exc),
                    )
                )
                errors.append(
                    SFTPPollError(
                        filename=entry.filename,
                        remote_path=entry.remote_path,
                        error_code=exc.error_code,
                        message=str(exc),
                    )
                )
            except DuplicateEditionConflictError as exc:
                failed_count += 1
                logger.warning(
                    "SFTP edition SHA-256 conflict for remote_path=%s: %s",
                    entry.remote_path,
                    exc,
                )
                outcomes.append(
                    SFTPPollFileOutcome(
                        filename=entry.filename,
                        remote_path=entry.remote_path,
                        status="failed",
                        error_code="DUPLICATE_EDITION_CONFLICT",
                        error_message=str(exc),
                    )
                )
                errors.append(
                    SFTPPollError(
                        filename=entry.filename,
                        remote_path=entry.remote_path,
                        error_code="DUPLICATE_EDITION_CONFLICT",
                        message=str(exc),
                    )
                )
            except Exception as exc:
                failed_count += 1
                err_code = getattr(exc, "error_code", "SFTP_UNEXPECTED_ERROR")
                logger.warning(
                    "Unexpected SFTP acquisition failure (%s) for remote_path=%s: %s",
                    type(exc).__name__,
                    entry.remote_path,
                    exc,
                )
                outcomes.append(
                    SFTPPollFileOutcome(
                        filename=entry.filename,
                        remote_path=entry.remote_path,
                        status="failed",
                        error_code=str(err_code),
                        error_message=str(exc),
                    )
                )
                errors.append(
                    SFTPPollError(
                        filename=entry.filename,
                        remote_path=entry.remote_path,
                        error_code=str(err_code),
                        message=str(exc),
                    )
                )

        return SFTPPollSummary(
            status="ok",
            acquired_count=acquired_count,
            deduplicated_count=deduplicated_count,
            skipped_incomplete_count=skipped_incomplete_count,
            failed_count=failed_count,
            inspected_count=len(bounded_candidates),
            total_candidates=len(candidates),
            outcomes=tuple(outcomes),
            errors=tuple(errors),
        )
    finally:
        resolved_transport.close()


__all__ = [
    "DEFAULT_ALLOWED_SFTP_EXTENSIONS",
    "DEFAULT_IGNORE_INCOMPLETE_SUFFIXES",
    "LocalSFTPSimulatorTransport",
    "ParamikoSFTPTransport",
    "ResolvedRemoteEditionMetadata",
    "SFTPAcquisitionError",
    "SFTPConnectionConfig",
    "SFTPConnectionError",
    "SFTPHostKeyMismatchError",
    "SFTPIncompleteUploadError",
    "SFTPInvalidFileError",
    "SFTPPollError",
    "SFTPPollFileOutcome",
    "SFTPPollSummary",
    "SFTPPullAdapter",
    "SFTPRemoteEntry",
    "SFTPTransportProtocol",
    "compute_host_key_sha256_fingerprint",
    "format_openssh_known_hosts_line",
    "poll_sftp_feed",
    "verify_host_key_fingerprint",
]
