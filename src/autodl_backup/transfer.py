import random
import time
from collections import defaultdict
from pathlib import PurePosixPath
from typing import Callable, Iterator, Optional, Sequence

from .backends.base import Backend
from .errors import BackupError, diagnosis
from .scanner import FileEntry, Inventory, validate_remote_part
from .task_manager import TaskStore

RETRYABLE = {"missing", "network", "limited"}
PAUSING = {"auth", "cookie", "quota", "login_api"}
Outcome = tuple[FileEntry, str, int, Optional[str]]


def _join(root: str, relative: str) -> str:
    return root.rstrip("/") + "/" + relative


def _batches(inventory: Inventory, destination: str) -> Iterator[tuple[str, list[FileEntry]]]:
    groups = defaultdict(list)
    for entry in inventory.files:
        parent = PurePosixPath(entry.relative).parent.as_posix()
        remote = destination if parent == "." else _join(destination, parent)
        groups[remote].append(entry)
    for remote, files in groups.items():
        batch = []
        length = 0
        for entry in files:
            cost = len(str(inventory.source / entry.relative).encode("utf-8")) + 3
            if batch and (len(batch) >= 32 or length + cost > 16000):
                yield remote, batch
                batch, length = [], 0
            batch.append(entry)
            length += cost
        yield remote, batch


def _validate(inventory: Inventory) -> None:
    if any(ord(char) < 32 or 0x7F <= ord(char) <= 0x9F for char in str(inventory.source)):
        raise BackupError("path", "源目录路径中含有控制字符。")
    for directory in inventory.directories:
        for part in directory.split("/"):
            validate_remote_part(part)
    for entry in inventory.files:
        validate_remote_part(PurePosixPath(entry.relative).name, directory=False)


def _upload_batch(
    backend: Backend,
    inventory: Inventory,
    files: Sequence[FileEntry],
    remote: str,
    parallel: int,
    load: int,
    retries: int,
    norapid: bool,
    pausing: Callable[[], bool],
) -> tuple[list[Outcome], Optional[BackupError]]:
    outcomes: list[Outcome] = []
    pending = list(files)
    for attempt in range(1, retries + 2):
        if pausing():
            return outcomes, BackupError("pause", "任务已暂停。")
        valid = []
        for entry in pending:
            if entry.unchanged(inventory.source):
                valid.append(entry)
            else:
                outcomes.append((entry, "FAILED", attempt - 1, "source_changed"))
        if not valid:
            return outcomes, None
        try:
            receipts, error = backend.upload(
                [inventory.source / entry.relative for entry in valid],
                remote,
                parallel,
                load,
                norapid,
            )
        except BackupError as exc:
            receipts, error = set(), exc
        pending = []
        for entry in valid:
            target = _join(remote, PurePosixPath(entry.relative).name)
            if target not in receipts:
                pending.append(entry)
            elif entry.unchanged(inventory.source):
                outcomes.append((entry, "SUCCESS", attempt, None))
            else:
                outcomes.append((entry, "FAILED", attempt, "source_changed"))
        if error and error.category in PAUSING:
            return outcomes, error
        if not pending:
            # Preserve an upstream failure even if it also printed all receipts.
            if error:
                return [
                    (entry, "FAILED", count, error.category)
                    if status == "SUCCESS"
                    else (entry, status, count, category)
                    for entry, status, count, category in outcomes
                ], error
            return outcomes, None
        error = error or diagnosis("unconfirmed")
        if error.category not in RETRYABLE or attempt > retries:
            outcomes.extend((entry, "FAILED", attempt, error.category) for entry in pending)
            return outcomes, error
        time.sleep(min(2 ** (attempt - 1), 15) + random.uniform(0, 0.5))
    raise AssertionError("retry loop must return")


def run_direct(
    backend: Backend,
    store: TaskStore,
    task_id: str,
    inventory: Inventory,
    destination: str,
    parallel: int,
    load: int,
    retries: int,
    norapid: bool,
    log: Callable[[str], None],
) -> None:
    _validate(inventory)
    store.inventory(task_id, inventory.files, inventory.bytes)
    backend.auth_status()
    store.phase(task_id, "创建网盘目录")
    base_parts = destination.strip("/").split("/") if destination != "/" else []
    directories = ["/" + "/".join(base_parts[:i]) for i in range(1, len(base_parts) + 1)]
    directories.extend(_join(destination, relative) for relative in inventory.directories)
    for directory in directories:
        if store.pausing(task_id):
            raise BackupError("pause", "任务已暂停。")
        backend.ensure_directory(directory)
    store.phase(task_id, "传输（含客户端内部 MD5 计算）")
    log(f"开始传输。文件 {len(inventory.files)} 个，单文件并发 {parallel}，文件并发 {load}。")
    consecutive_failures = 0
    for remote, batch in _batches(inventory, destination):
        outcomes, error = _upload_batch(
            backend,
            inventory,
            batch,
            remote,
            parallel,
            load,
            retries,
            norapid,
            lambda: store.pausing(task_id),
        )
        store.record(task_id, outcomes)
        progress = store.get(task_id)
        extra = f" {error.message}" if error else ""
        log(
            f"已确认 {progress['success']}/{progress['files']} 个，失败 {progress['failed']} 个。{extra}"
        )
        if error and error.category in PAUSING | {"pause"}:
            raise error
        consecutive_failures = consecutive_failures + 1 if error else 0
        if consecutive_failures >= 3:
            raise BackupError("circuit", "连续三个上传批次失败，任务已暂停。")
    if store.pausing(task_id):
        raise BackupError("pause", "任务已暂停。")
    task = store.get(task_id)
    if task["success"] != task["files"]:
        raise diagnosis("unconfirmed")
