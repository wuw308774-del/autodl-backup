import os
import re
import stat
from collections import Counter
from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from pathlib import Path

from .errors import BackupError

SMALL = 1024 * 1024
LARGE = 100 * SMALL
PRIVATE_PATTERNS = (
    ".git",
    ".cache",
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache",
    ".mypy_cache",
    ".ssh",
    ".gnupg",
    ".aws",
    ".azure",
    ".kube",
    ".docker",
    ".git-credentials",
    ".netrc",
    ".npmrc",
    ".pypirc",
    ".env",
    ".env.*",
    "id_rsa",
    "id_ed25519",
    "*.pem",
    "*.key",
    "*.p12",
    "*.pfx",
    "pcs_config.json",
    "pcs_uploading.json",
    "baidupcs-go",
    "cookies",
    "cookies-*",
    "cookies.sqlite*",
    "login data*",
    "logins.json",
    "key4.db",
    "credentials.db",
    "*.tmp",
    "*.swp",
    "*.part",
)
KINDS = {
    ".png": "图片/数据集",
    ".jpg": "图片/数据集",
    ".jpeg": "图片/数据集",
    ".webp": "图片/数据集",
    ".parquet": "数据集",
    ".csv": "数据集",
    ".jsonl": "数据集",
    ".pt": "模型权重",
    ".pth": "模型权重",
    ".ckpt": "模型权重",
    ".safetensors": "模型权重",
    ".onnx": "模型权重",
    ".log": "训练日志",
    ".py": "项目代码",
    ".ipynb": "项目代码",
    ".sh": "项目代码",
}
UNSAFE_CHARACTERS = re.compile(r'[<>:"\\|?*\x00-\x1f\x7f-\x9f\ud800-\udfff]')


@dataclass(frozen=True)
class FileEntry:
    relative: str
    size: int
    mtime_ns: int
    device: int
    inode: int

    def unchanged(self, source: Path) -> bool:
        path = source / self.relative
        try:
            if path.resolve(strict=True) != path:
                return False
            info = path.lstat()
        except (OSError, RuntimeError):
            return False
        return stat.S_ISREG(info.st_mode) and (
            info.st_size,
            info.st_mtime_ns,
            info.st_dev,
            info.st_ino,
        ) == (self.size, self.mtime_ns, self.device, self.inode)


@dataclass
class Inventory:
    source: Path
    directories: list[str] = field(default_factory=list)
    files: list[FileEntry] = field(default_factory=list)
    bytes: int = 0
    excluded: int = 0
    links: int = 0
    special: int = 0
    extensions: Counter = field(default_factory=Counter)
    kinds: Counter = field(default_factory=Counter)
    sizes: Counter = field(default_factory=Counter)
    directory_bytes: Counter = field(default_factory=Counter)


def _excluded(name: str, relative: str, patterns: tuple[str, ...]) -> bool:
    return any(fnmatchcase(name.lower(), pattern) for pattern in PRIVATE_PATTERNS) or any(
        fnmatchcase(relative, pattern) or ("/" not in pattern and fnmatchcase(name, pattern))
        for pattern in patterns
    )


def scan(source: Path, excludes: tuple[str, ...], protected: tuple[Path, ...]) -> Inventory:
    if any(source.is_relative_to(path) for path in protected) or any(
        _excluded(part, "", ()) for part in source.parts
    ):
        raise BackupError("source", "源目录属于默认排除范围。")
    result = Inventory(source)
    pending = [source]
    try:
        while pending:
            directory = pending.pop()
            with os.scandir(directory) as entries:
                for entry in entries:
                    path = Path(entry.path)
                    relative = path.relative_to(source).as_posix()
                    if path in protected or _excluded(entry.name, relative, excludes):
                        result.excluded += 1
                        continue
                    if entry.is_symlink() or _is_reparse_point(entry):
                        result.links += 1
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        pending.append(path)
                        result.directories.append(relative)
                        if relative.count("/") < 2:
                            result.directory_bytes[relative] += 0
                        continue
                    # Windows DirEntry.stat() may omit the device and file ID.
                    info = path.lstat()
                    if not stat.S_ISREG(info.st_mode):
                        result.special += 1
                        continue
                    result.files.append(
                        FileEntry(
                            relative, info.st_size, info.st_mtime_ns, info.st_dev, info.st_ino
                        )
                    )
                    result.bytes += info.st_size
                    extension = path.suffix.lower()
                    result.extensions[extension or "无后缀"] += 1
                    result.kinds[KINDS.get(extension, "其他")] += 1
                    size = info.st_size
                    result.sizes[
                        "小于 1 MiB"
                        if size < SMALL
                        else ("至少 100 MiB" if size >= LARGE else "1–100 MiB")
                    ] += 1
                    parents = relative.split("/")[:-1]
                    for depth in range(1, min(2, len(parents)) + 1):
                        result.directory_bytes["/".join(parents[:depth])] += size
    except OSError as exc:
        raise BackupError("source", "扫描失败。请检查目录的读取和遍历权限以及磁盘状态。") from exc
    result.directories.sort()
    result.files.sort(key=lambda entry: entry.relative)
    return result


def _is_reparse_point(entry: os.DirEntry) -> bool:
    return os.name == "nt" and bool(
        entry.stat(follow_symlinks=False).st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def validate_remote_part(part: str, directory: bool = True) -> None:
    if (
        not part
        or part in {".", ".."}
        or UNSAFE_CHARACTERS.search(part)
        or (directory and ("[" in part or "]" in part))
        or part != part.strip()
    ):
        raise BackupError(
            "path", "存在网盘或客户端不支持的路径。请运行 scan --paths 后调整备份范围。"
        )


def remote_destination(path: str) -> str:
    if path == "/":
        return path
    if not path.startswith("/"):
        raise BackupError("path", "网盘目标必须是以 / 开头的绝对路径。")
    result = path.removesuffix("/")
    for part in result[1:].split("/"):
        validate_remote_part(part)
    return result
