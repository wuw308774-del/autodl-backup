import os
import shutil
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from .errors import BackupError

DATA_ROOTS = (Path("/root/autodl-tmp"), Path("/autodl-tmp"), Path("/data"), Path("/mnt/data"))


def private_directory(path: Path) -> None:
    if path.is_symlink():
        raise BackupError("permissions", "状态或认证目录不能是符号链接。")
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if os.name == "posix":
        info = path.stat()
        if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) & 0o077:
            raise BackupError("permissions", "状态或认证目录必须由当前用户拥有且权限为 0700。")


@dataclass(frozen=True)
class Settings:
    state: Path
    auth: Path
    binary: Optional[str]

    @classmethod
    def load(cls) -> "Settings":
        base = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state")
        state = Path(os.environ.get("AUTODL_BACKUP_STATE_DIR") or base / "autodl-backup")
        state = state.expanduser().absolute()
        auth = Path(os.environ.get("AUTODL_BACKUP_PCS_CONFIG_DIR") or state / "pcs")
        auth = auth.expanduser().absolute()
        if state.resolve() == auth.resolve() or state.resolve().is_relative_to(auth.resolve()):
            raise BackupError("permissions", "认证目录必须与状态目录分开。")
        executable = os.environ.get("AUTODL_BACKUP_PCS") or "BaiduPCS-Go"
        binary = shutil.which(executable)
        installed = state / "bin" / ("BaiduPCS-Go.exe" if os.name == "nt" else "BaiduPCS-Go")
        if executable == "BaiduPCS-Go" and binary is None and installed.is_file():
            binary = shutil.which(str(installed))
        return cls(state, auth, str(Path(binary).absolute()) if binary else None)

    def prepare_auth(self) -> None:
        private_directory(self.auth)
        for entry in self.auth.iterdir():
            info = entry.lstat()
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_nlink != 1
                or (os.name == "posix" and info.st_uid != os.geteuid())
            ):
                raise BackupError("permissions", "认证目录存在非普通文件或文件所有权异常。")
            if os.name == "posix" and stat.S_IMODE(info.st_mode) != 0o600:
                entry.chmod(0o600)

    @property
    def protected(self) -> tuple[Path, ...]:
        result = [self.state, self.auth, Path.home() / ".config" / "BaiduPCS-Go"]
        for name in ("BAIDUPCS_GO_CONFIG_DIR", "APPDATA"):
            value = os.environ.get(name)
            if value and Path(value).is_absolute():
                result.append(Path(value) / "BaiduPCS-Go" if name == "APPDATA" else Path(value))
        return tuple(path.resolve() for path in result)


def available_data_roots() -> list[Path]:
    # A non-root user may lack traversal permission on /root.
    return [
        path for path in DATA_ROOTS if os.path.isdir(path) and os.access(path, os.R_OK | os.X_OK)
    ]


def choose_source(source: Optional[Path]) -> Path:
    if source is None:
        source = next(iter(available_data_roots()), None)
    if source is None:
        raise BackupError("source", "未发现常见数据盘。请用 --source 指定数据目录。")
    if source.is_symlink():
        raise BackupError("source", "源目录不能是符号链接。")
    if not source.is_dir():
        raise BackupError("source", "源目录不存在或无法访问。")
    source = source.resolve()
    if source == Path(source.anchor):
        raise BackupError("source", "请指定科研数据目录。扫描文件系统根目录会包含系统文件。")
    return source
