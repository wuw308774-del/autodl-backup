import os
import platform
import re
import shutil
import socket
from pathlib import Path
from typing import Iterator, Optional

from .config import DATA_ROOTS, Settings


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _positive(text: str) -> Optional[int]:
    try:
        value = int(text)
    except ValueError:
        return None
    return value if 0 < value < 2**62 else None


def _unescape(value: str) -> str:
    return re.sub(r"\\([0-7]{3})", lambda match: chr(int(match[1], 8)), value)


def _cgroup_paths(process: str, mounts: str) -> Iterator[tuple[str, Path]]:
    groups = {}
    for line in process.splitlines():
        fields = line.split(":", 2)
        if len(fields) == 3:
            groups.update((key, fields[2]) for key in fields[1].split(","))
    for line in mounts.splitlines():
        before, marker, after = line.partition(" - ")
        left, right = before.split(), after.split()
        if not marker or len(left) < 5 or len(right) < 3:
            continue
        if right[0] not in {"cgroup", "cgroup2"}:
            continue
        controllers = [""] if right[0] == "cgroup2" else right[2].split(",")
        base = Path(_unescape(left[4]))
        mount_root = Path(_unescape(left[3]))
        for controller in {"", "memory", "cpu"}.intersection(controllers, groups):
            process_path = Path(groups[controller])
            if ".." in process_path.parts or not process_path.is_relative_to(mount_root):
                continue
            current = base / process_path.relative_to(mount_root)
            for directory in (current, *current.parents):
                yield controller, directory
                if directory == base:
                    break


def cgroup_limits() -> tuple[Optional[float], Optional[int]]:
    base = Path("/sys/fs/cgroup")
    paths = list(
        _cgroup_paths(_read(Path("/proc/self/cgroup")), _read(Path("/proc/self/mountinfo")))
    )
    if not paths:
        paths = [
            ("", base),
            ("memory", base / "memory"),
            ("cpu", base / "cpu"),
            ("cpu", base / "cpu,cpuacct"),
        ]
    quotas = []
    memory = []
    for controller, path in paths:
        if controller in {"", "memory"}:
            name = "memory.max" if controller == "" else "memory.limit_in_bytes"
            value = _positive(_read(path / name))
            if value is not None:
                memory.append(value)
        if controller == "":
            cpu = _read(path / "cpu.max").split()
            quota, period = map(_positive, cpu[:2]) if len(cpu) >= 2 else (None, None)
        elif controller == "cpu":
            quota = _positive(_read(path / "cpu.cfs_quota_us"))
            period = _positive(_read(path / "cpu.cfs_period_us"))
        else:
            continue
        if quota and period:
            quotas.append(quota / period)
    return min(quotas, default=None), min(memory, default=None)


def effective_cpu() -> int:
    try:
        return len(os.sched_getaffinity(0))
    except (AttributeError, OSError):
        return os.cpu_count() or 1


def detect(settings: Settings, source: Optional[Path], network_check: bool) -> dict:
    quota, memory = cgroup_limits()
    roots = [path for path in DATA_ROOTS if path.is_dir()]
    disks = []
    for path in dict.fromkeys([source, *roots]):
        if path is not None:
            try:
                usage = shutil.disk_usage(path)
            except OSError:
                continue
            disks.append(
                {
                    "path": str(path),
                    "mount": os.path.ismount(path),
                    "total": usage.total,
                    "used": usage.used,
                    "free": usage.free,
                    "readable": os.access(path, os.R_OK | os.X_OK),
                }
            )
    network = None
    if network_check:
        network = {}
        for host in ("pan.baidu.com", "pcs.baidu.com"):
            try:
                with socket.create_connection((host, 443), timeout=2):
                    network[host] = True
            except OSError:
                network[host] = False
    state_parent = next(
        (path for path in (settings.state, *settings.state.parents) if path.exists()),
        Path.cwd(),
    )
    return {
        "system": f"{platform.system()} {platform.release()}",
        "architecture": platform.machine(),
        "python": platform.python_version(),
        "platform_hint": "AutoDL" if DATA_ROOTS[0] in roots else platform.system(),
        "logical_cpu": os.cpu_count(),
        "affinity_cpu": effective_cpu(),
        "cpu_quota": quota,
        "cgroup_memory_bytes": memory,
        "disks": disks,
        "baidupcs": settings.binary,
        "screen": shutil.which("screen"),
        "tcp_443": network,
        "state_path": str(settings.state),
        "state_writable": os.access(state_parent, os.W_OK | os.X_OK),
    }
