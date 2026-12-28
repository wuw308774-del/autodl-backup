import json
import os
import re
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator, Optional, Sequence

from .config import private_directory
from .errors import BackupError
from .scanner import FileEntry

TASK_ID = re.compile(r"[0-9a-f]{16}")


class TaskStore:
    def __init__(self, root: Path):
        private_directory(root)
        self.root = root
        self._db = sqlite3.connect(root / "tasks.sqlite3", timeout=15)
        self._db.row_factory = sqlite3.Row
        self._db.executescript(
            """
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS tasks (
                id TEXT PRIMARY KEY, source TEXT NOT NULL, destination TEXT NOT NULL,
                options TEXT NOT NULL, status TEXT NOT NULL, phase TEXT NOT NULL,
                created_at REAL NOT NULL, completed_at REAL, pid INTEGER,
                files INTEGER NOT NULL DEFAULT 0, bytes INTEGER NOT NULL DEFAULT 0,
                success INTEGER NOT NULL DEFAULT 0, failed INTEGER NOT NULL DEFAULT 0,
                confirmed_bytes INTEGER NOT NULL DEFAULT 0, error TEXT, pause INTEGER DEFAULT 0
            );
            CREATE UNIQUE INDEX IF NOT EXISTS active_destination ON tasks(destination)
                WHERE status IN ('PENDING', 'RUNNING');
            CREATE TABLE IF NOT EXISTS items (
                task_id TEXT NOT NULL, relative TEXT NOT NULL, size INTEGER NOT NULL,
                mtime_ns INTEGER NOT NULL, status TEXT NOT NULL, attempts INTEGER DEFAULT 0,
                error TEXT, PRIMARY KEY(task_id, relative)
            );
            """
        )

    def close(self) -> None:
        self._db.close()

    def reserve(self, source: Path, destination: str, options: dict) -> str:
        task_id = uuid.uuid4().hex[:16]
        try:
            with self._db:
                self._db.execute(
                    """INSERT INTO tasks(id, source, destination, options, status, phase, created_at)
                       VALUES (?, ?, ?, ?, 'PENDING', '等待启动', ?)""",
                    (task_id, str(source), destination, json.dumps(options), time.time()),
                )
        except sqlite3.IntegrityError:
            raise BackupError("duplicate", "已有任务正在写入该网盘目标。") from None
        return task_id

    def get(self, task_id: str) -> sqlite3.Row:
        row = self._db.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
        if row is None:
            raise BackupError("task", "未找到该任务。")
        return row

    def tasks(self, limit: int = 50) -> list[sqlite3.Row]:
        return self._db.execute(
            "SELECT * FROM tasks ORDER BY created_at DESC LIMIT ?", (limit,)
        ).fetchall()

    def set_pid(self, task_id: str, pid: int) -> None:
        with self._db:
            self._db.execute("UPDATE tasks SET pid=? WHERE id=? AND pid IS NULL", (pid, task_id))

    def start(self, task_id: str) -> None:
        with self._db:
            cursor = self._db.execute(
                """UPDATE tasks SET status='RUNNING', phase='扫描', pid=?
                   WHERE id=? AND status='PENDING'""",
                (os.getpid(), task_id),
            )
            if not cursor.rowcount:
                raise BackupError("task", "任务已启动或结束。")

    def inventory(self, task_id: str, entries: Sequence[FileEntry], total_bytes: int) -> None:
        with self._db:
            self._db.executemany(
                """INSERT INTO items(task_id, relative, size, mtime_ns, status)
                   VALUES (?, ?, ?, ?, 'PENDING')""",
                ((task_id, e.relative, e.size, e.mtime_ns) for e in entries),
            )
            self._db.execute(
                "UPDATE tasks SET files=?, bytes=?, phase='登录检查' WHERE id=?",
                (len(entries), total_bytes, task_id),
            )

    def phase(self, task_id: str, phase: str) -> None:
        with self._db:
            self._db.execute("UPDATE tasks SET phase=? WHERE id=?", (phase, task_id))

    def record(
        self, task_id: str, outcomes: Sequence[tuple[FileEntry, str, int, Optional[str]]]
    ) -> None:
        if not outcomes:
            return
        with self._db:
            self._db.executemany(
                "UPDATE items SET status=?, attempts=?, error=? WHERE task_id=? AND relative=?",
                (
                    (status, attempts, error, task_id, e.relative)
                    for e, status, attempts, error in outcomes
                ),
            )
            self._db.execute(
                """UPDATE tasks SET success=success+?, failed=failed+?,
                   confirmed_bytes=confirmed_bytes+? WHERE id=?""",
                (
                    sum(status == "SUCCESS" for _, status, _, _ in outcomes),
                    sum(status == "FAILED" for _, status, _, _ in outcomes),
                    sum(e.size for e, status, _, _ in outcomes if status == "SUCCESS"),
                    task_id,
                ),
            )

    def finish(self, task_id: str, status: str, error: Optional[str] = None) -> None:
        with self._db:
            self._db.execute(
                """UPDATE tasks SET status=?, phase='结束', completed_at=?, error=?
                   WHERE id=? AND status IN ('PENDING','RUNNING')""",
                (status, time.time(), error, task_id),
            )

    def request_pause(self, task_id: str) -> None:
        with self._db:
            updated = self._db.execute(
                "UPDATE tasks SET pause=1 WHERE id=? AND status IN ('PENDING','RUNNING')",
                (task_id,),
            )
            if not updated.rowcount:
                raise BackupError("task", "任务当前无法暂停。")

    def pausing(self, task_id: str) -> bool:
        return bool(self.get(task_id)["pause"])

    def failed_items(self, task_id: str) -> Iterator[sqlite3.Row]:
        return iter(
            self._db.execute(
                "SELECT relative, attempts, error FROM items WHERE task_id=? AND status='FAILED' "
                "ORDER BY relative",
                (task_id,),
            )
        )

    def log_path(self, task_id: str) -> Path:
        if not TASK_ID.fullmatch(task_id):
            raise BackupError("task", "任务 ID 格式无效。")
        return self.root / f"{task_id}.log"


@contextmanager
def auth_lock(auth: Path) -> Iterator[None]:
    # The client shares an upload-state database with any process using this profile.
    with (auth / ".autodl-backup.lock").open("a+b") as lock:
        try:
            if os.name == "nt":
                import msvcrt

                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise BackupError("busy", "此认证配置正在被另一个 AutoDL-Backup 操作使用。") from None
        yield
