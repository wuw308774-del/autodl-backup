import hashlib
import os
import platform
import re
import shutil
import time
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from urllib.request import urlopen
from zipfile import BadZipFile, ZipFile

from .config import Settings, private_directory
from .errors import BackupError

VERSION = "v4.0.2"
RELEASE = f"https://github.com/qjfoidnh/BaiduPCS-Go/releases/download/{VERSION}"
ASSETS = {
    "x86_64": ("linux-amd64", "b5f51388b510433668ca22fa5a1cb8840fb4d9725c5edc830554645010a62339"),
    "aarch64": ("linux-arm64", "d3568749f6475f9409b2d395466fa495133ca97f0582dbb15649a7074ed0b7fc"),
}
LIMIT_BYTES = 128 * 1024**2
ALLOWED_HOST = re.compile(
    r"https://(?:github\.com|release-assets\.githubusercontent\.com|objects\.githubusercontent\.com)/"
)


def _fetch(url: str, path: Path) -> str:
    for attempt in range(3):
        try:
            with urlopen(url, timeout=30) as response, path.open("wb") as archive:
                if not ALLOWED_HOST.match(response.geturl()):
                    raise BackupError("dependency", "上游下载地址重定向到了非 GitHub 发行域名。")
                digest = hashlib.sha256()
                count = 0
                while chunk := response.read(1024**2):
                    count += len(chunk)
                    if count > LIMIT_BYTES:
                        raise BackupError("dependency", "安装包超过大小上限。")
                    digest.update(chunk)
                    archive.write(chunk)
            return digest.hexdigest()
        except OSError:
            if attempt == 2:
                raise BackupError("dependency", "下载上游发行包失败，请检查网络。") from None
            time.sleep(2**attempt)
    raise AssertionError("download loop must return")


def install(settings: Settings) -> Path:
    architecture = ASSETS.get(platform.machine().lower())
    if platform.system() != "Linux" or architecture is None:
        raise BackupError("dependency", "自动安装支持 Linux x86_64 和 aarch64。")
    private_directory(settings.state)
    directory = settings.state / "bin"
    private_directory(directory)
    target = directory / "BaiduPCS-Go"
    if target.exists() or target.is_symlink() or settings.binary:
        raise BackupError("dependency", "已检测到客户端，请运行 doctor 查看版本。")
    suffix, digest = architecture
    url = f"{RELEASE}/BaiduPCS-Go-{VERSION}-{suffix}.zip"
    with TemporaryDirectory(dir=directory) as temporary:
        work = Path(temporary)
        archive = work / "upstream.zip"
        if _fetch(url, archive) != digest:
            raise BackupError("dependency", "安装包的 SHA-256 与上游发行摘要不一致。")
        candidate = work / "BaiduPCS-Go"
        try:
            with ZipFile(archive) as package:
                members = [
                    entry
                    for entry in package.infolist()
                    if PurePosixPath(entry.filename).name == "BaiduPCS-Go"
                ]
                if len(members) != 1 or members[0].is_dir() or members[0].file_size > LIMIT_BYTES:
                    raise BackupError("dependency", "安装包内的可执行文件格式异常。")
                with package.open(members[0]) as source, candidate.open("xb") as output:
                    shutil.copyfileobj(source, output)
            candidate.chmod(0o700)
            os.link(candidate, target)
        except (OSError, BadZipFile):
            raise BackupError("dependency", "写入本地客户端失败，已有安装应保持原样。") from None
    return target
