"""Hardware-aware newspaper resource plans and admission checks (no Paddle imports)."""
from __future__ import annotations

from dataclasses import asdict, dataclass
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from typing import Optional

MIB = 1024 * 1024
PLAN_NAME = ".newspaper-resource-plan.json"


class AdaptiveResourcePause(RuntimeError):
    """A temporary resource admission stop, not an OCR failure."""

PLAN_KEYS = (
    "NEWSPAPER_RENDER_PREFETCH_PAGES", "NEWSPAPER_RENDER_CONCURRENCY",
    "NEWSPAPER_RECONSTRUCTION_BACKLOG", "NEWSPAPER_RECONSTRUCTION_CONCURRENCY",
    "NEWSPAPER_PADDLE_TILE_BATCH_SIZE", "NEWSPAPER_PADDLE_RECOGNITION_BATCH_SIZE",
)


@dataclass(frozen=True)
class HardwareSnapshot:
    cpu_cores: int
    ram_total_mib: int
    ram_available_mib: int
    gpu_total_mib: Optional[int] = None
    gpu_free_mib: Optional[int] = None
    gpu_temperature_c: Optional[int] = None
    cpu_load_per_core: Optional[float] = None


def _read(path: str) -> Optional[str]:
    try:
        return Path(path).read_text(encoding="ascii").strip()
    except OSError:
        return None


def _positive_int(value: Optional[str]) -> Optional[int]:
    try:
        number = int(value) if value is not None else 0
        return number if 0 < number < (1 << 60) else None
    except ValueError:
        return None


def _linux_memory() -> tuple[int, int]:
    values = {}
    for line in (_read("/proc/meminfo") or "").splitlines():
        key, _, value = line.partition(":")
        if key in {"MemTotal", "MemAvailable"}:
            values[key] = int(value.split()[0]) * 1024
    total = values.get("MemTotal", 0)
    available = values.get("MemAvailable", 0)
    limit = _positive_int(_read("/sys/fs/cgroup/memory.max"))
    used = _positive_int(_read("/sys/fs/cgroup/memory.current"))
    if limit is None:
        limit = _positive_int(_read("/sys/fs/cgroup/memory/memory.limit_in_bytes"))
        used = _positive_int(_read("/sys/fs/cgroup/memory/memory.usage_in_bytes"))
    if limit is not None:
        total = min(total, limit) if total else limit
        if used is not None:
            available = min(available, max(0, limit - used)) if "MemAvailable" in values else max(0, limit - used)
    return total // MIB, available // MIB


def _windows_memory() -> tuple[int, int]:
    import ctypes

    class MemoryStatus(ctypes.Structure):
        _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong)] + [
            (name, ctypes.c_ulonglong) for name in ("total", "available", "page_total", "page_available",
                                                  "virtual_total", "virtual_available", "extended")]
    status = MemoryStatus()
    status.length = ctypes.sizeof(status)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        return 0, 0
    return status.total // MIB, status.available // MIB


def _cpu_count() -> int:
    cores = os.cpu_count() or 1
    if hasattr(os, "sched_getaffinity"):
        cores = min(cores, len(os.sched_getaffinity(0)))
    quota = _read("/sys/fs/cgroup/cpu.max")
    if quota:
        parts = quota.split()
        if len(parts) == 2:
            count, period = _positive_int(parts[0]), _positive_int(parts[1])
            if count and period:
                cores = min(cores, max(1, math.floor(count / period)))
    else:
        count = _positive_int(_read("/sys/fs/cgroup/cpu/cpu.cfs_quota_us"))
        period = _positive_int(_read("/sys/fs/cgroup/cpu/cpu.cfs_period_us"))
        if count and period:
            cores = min(cores, max(1, math.floor(count / period)))
    return max(1, cores)


def probe_hardware(*, include_gpu: bool = False, device: str = "gpu:0") -> HardwareSnapshot:
    cores = _cpu_count()
    total, available = _windows_memory() if os.name == "nt" else _linux_memory()
    try:
        load = os.getloadavg()[0] / cores if hasattr(os, "getloadavg") else None
    except OSError:
        load = None
    gpu_total = gpu_free = temp = None
    if include_gpu:
        try:
            output = subprocess.check_output([
                "nvidia-smi", "--query-gpu=memory.total,memory.free,temperature.gpu",
                "--format=csv,noheader,nounits",
            ], text=True, stderr=subprocess.DEVNULL, timeout=3)
            rows = [line.split(",") for line in output.splitlines() if line.strip()]
            index = int(device.split(":", 1)[-1]) if ":" in device else 0
            if 0 <= index < len(rows) and len(rows[index]) == 3:
                gpu_total, gpu_free, temp = (_positive_int(value.strip()) for value in rows[index])
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
    return HardwareSnapshot(cores, total, available, gpu_total, gpu_free, temp, load)


def select_profile(snapshot: HardwareSnapshot, *, max_tiles: int = 2, max_recognition: int = 4) -> dict[str, int]:
    """Conservative startup ceilings based on resources visible to the actual container."""
    # The local 7.6 GiB WSL lab reached just 1.14 GiB available during one-page inference.
    # Reserve room for the GPU model, API, database and broker before enabling CPU overlap.
    ram = snapshot.ram_total_mib
    available = snapshot.ram_available_mib
    cores = snapshot.cpu_cores
    vram = snapshot.gpu_total_mib or 0
    gpu_free = snapshot.gpu_free_mib or 0
    render_buffer = reconstruction_buffer = 0
    render_workers = reconstruction_workers = 1
    if ram >= 10 * 1024 and available >= 7 * 1024 and cores >= 4 and vram >= 4 * 1024:
        render_buffer, reconstruction_buffer = 1, 2
        if ram >= 16 * 1024 and available >= 10 * 1024 and cores >= 8 and vram >= 8 * 1024:
            render_buffer, reconstruction_buffer = 2, 3
            render_workers = reconstruction_workers = 2
        if ram >= 32 * 1024 and available >= 18 * 1024 and cores >= 16 and vram >= 16 * 1024:
            render_buffer, reconstruction_buffer = 4, 6
            render_workers = reconstruction_workers = 3
    tiles = 1
    recognition = 0
    if ram >= 16 * 1024 and available >= 10 * 1024 and vram >= 12 * 1024 and gpu_free >= 8 * 1024:
        tiles = min(2, max(1, max_tiles))
        recognition = min(2, max(0, max_recognition))
    if ram >= 32 * 1024 and available >= 18 * 1024 and vram >= 24 * 1024 and gpu_free >= 16 * 1024:
        tiles = min(4, max(1, max_tiles))
        recognition = min(4, max(0, max_recognition))
    return dict(zip(PLAN_KEYS, (render_buffer, render_workers, reconstruction_buffer,
                                reconstruction_workers, tiles, recognition)))


def pressure_reason(snapshot: HardwareSnapshot, *, stage: str, max_gpu_temperature: int = 82,
                    model_warm: bool = True, in_progress: bool = False) -> Optional[str]:
    """Return a transient admission reason rather than consuming the job's retry budget."""
    if snapshot.ram_total_mib <= 0:
        return "ram_telemetry_unavailable"
    reserve = max(1200, min(4096, int(snapshot.ram_total_mib * 0.15)))
    if stage == "gpu" and not model_warm and not in_progress:
        reserve = max(reserve, min(6144, 4096 + reserve))
    if stage == "reconstruct":
        reserve = max(768, reserve // 2)
    if snapshot.ram_available_mib < reserve:
        return "low_ram_headroom"
    if not in_progress and stage != "reconstruct" and snapshot.cpu_load_per_core is not None:
        if snapshot.cpu_load_per_core > 1.5:
            return "high_cpu_load"
    if stage == "gpu":
        if snapshot.gpu_free_mib is None or snapshot.gpu_temperature_c is None:
            return "gpu_telemetry_unavailable"
        threshold = max_gpu_temperature if in_progress else max_gpu_temperature - 5
        if snapshot.gpu_temperature_c >= threshold:
            return "gpu_temperature_high"
        if not in_progress and snapshot.gpu_free_mib < (256 if model_warm else 1024):
            return "low_gpu_memory_headroom"
    return None


def runtime_tile_batch(snapshot: HardwareSnapshot, ceiling: int) -> int:
    if snapshot.gpu_free_mib is None or snapshot.gpu_temperature_c is None:
        return 1
    if snapshot.gpu_free_mib < 8192 or snapshot.ram_available_mib < 4096 or snapshot.gpu_temperature_c >= 75:
        return 1
    return max(1, min(ceiling, snapshot.gpu_free_mib // 4096, snapshot.ram_available_mib // 2048))


def write_plan(root: str, snapshot: HardwareSnapshot, profile: dict[str, int]) -> None:
    target = Path(root) / PLAN_NAME
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=target.parent, delete=False) as handle:
        temp = Path(handle.name)
        json.dump({"version": 1, "hardware": asdict(snapshot), "profile": profile}, handle)
    try:
        os.replace(temp, target)
    finally:
        temp.unlink(missing_ok=True)


def read_plan(root: str) -> dict[str, int]:
    payload = json.loads((Path(root) / PLAN_NAME).read_text(encoding="utf-8"))
    if payload.get("version") != 1 or set(payload.get("profile", {})) != set(PLAN_KEYS):
        raise RuntimeError("Newspaper adaptive resource plan is missing or invalid; rerun the probe")
    profile = payload["profile"]
    bounds = ((0, 16), (1, 4), (0, 16), (1, 4), (1, 8), (0, 32))
    for key, (minimum, maximum) in zip(PLAN_KEYS, bounds):
        if type(profile[key]) is not int or not minimum <= profile[key] <= maximum:
            raise RuntimeError(f"Invalid adaptive resource ceiling: {key}")
    return profile


def main() -> None:
    from eureka.core.config import get_settings
    cfg = get_settings()
    if "--write" in sys.argv and not cfg.NEWSPAPER_ADAPTIVE_RESOURCES_ENABLED:
        print("Adaptive resources disabled; manual configuration retained.", flush=True)
        return
    snapshot = probe_hardware(include_gpu=True, device=cfg.NEWSPAPER_PADDLE_DEVICE)
    profile = select_profile(snapshot, max_tiles=cfg.NEWSPAPER_ADAPTIVE_MAX_TILE_BATCH,
                             max_recognition=cfg.NEWSPAPER_ADAPTIVE_MAX_RECOGNITION_BATCH)
    if "--write" in sys.argv and cfg.NEWSPAPER_ADAPTIVE_RESOURCES_ENABLED:
        write_plan(cfg.NEWSPAPER_STORAGE_ROOT, snapshot, profile)
    print(json.dumps({"hardware": asdict(snapshot), "profile": profile}), flush=True)


if __name__ == "__main__":
    main()
