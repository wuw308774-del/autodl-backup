import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryFile
from typing import Optional, Sequence

from ..config import Settings
from ..errors import BackupError, classify, diagnosis

RECEIPT = re.compile(r"^\[\d+\] (?:上传文件|秒传)成功, 保存到网盘路径: (/.+)$", re.M)
VERSION = re.compile(r"\bBaiduPCS-Go(?:\.exe)? version (v[\w.+-]+)")
LIST_COUNTS = re.compile(
    r"^[ \t]*总:[ \t]*\d+(?:\.\d+)?[A-Z]+[ \t]+"
    r"文件总数:[ \t]*(\d+),[ \t]*目录总数:[ \t]*(\d+)[ \t]*$",
    re.M,
)
LIST_ROW = re.compile(
    r"^[ \t]*\d+[ \t]+(-|\d+(?:\.\d+)?[A-Z]+)[ \t]+"
    r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}[ \t]+(.+?) *$",
    re.M,
)


@dataclass(frozen=True)
class CommandResult:
    returncode: int
    output: str


class BaiduPCSBackend:
    def __init__(self, settings: Settings):
        if not settings.binary:
            raise BackupError(
                "dependency", "找不到 BaiduPCS-Go。请运行 doctor 或 install-backend。"
            )
        self.settings = settings
        self.binary = settings.binary

    def _env(self) -> dict[str, str]:
        return dict(
            os.environ, BAIDUPCS_GO_CONFIG_DIR=str(self.settings.auth), BAIDUPCS_GO_VERBOSE="0"
        )

    def _run(self, *args: str, timeout: int = 30, private_output: bool = False) -> CommandResult:
        # Root listings can be large. Never publish raw diagnostic output.
        try:
            if private_output:
                process = subprocess.run(
                    [self.binary, *args],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    env=self._env(),
                    timeout=timeout,
                    check=False,
                )
                return CommandResult(process.returncode, process.stdout.decode("utf-8", "replace"))
            with TemporaryFile() as output:
                process = subprocess.run(
                    [self.binary, *args],
                    stdin=subprocess.DEVNULL,
                    stdout=output,
                    stderr=subprocess.STDOUT,
                    env=self._env(),
                    timeout=timeout,
                    check=False,
                )
                output.seek(0)
                limit = 8 * 1024**2
                content = output.read(limit + 1)
                if len(content) > limit:
                    raise diagnosis("client")
                decoded = content.decode("utf-8", "replace").replace("\r\n", "\n")
                return CommandResult(process.returncode, decoded)
        except subprocess.TimeoutExpired:
            raise diagnosis("network") from None
        except OSError:
            raise diagnosis("client") from None

    def capabilities(self) -> tuple[str, bool]:
        version = self._run("--version")
        match = VERSION.search(version.output)
        if version.returncode or not match:
            raise diagnosis("client")
        help_text = self._run("upload", "--help")
        flags = ("-p", "-l", "--retry", "--policy", "--norapid")
        supported = help_text.returncode == 0 and all(
            re.search(r"(?m)^\s*" + re.escape(flag) + r"\s", help_text.output) for flag in flags
        )
        return match[1], supported

    def auth_status(self) -> None:
        who = self._run("who")
        if who.returncode or not re.search(r"(?m)^当前帐号 uid:\s*[1-9]\d*,", who.output):
            raise diagnosis("auth")
        quota = self._run("quota")
        total = re.search(r"总空间:\s*(\d+(?:\.\d+)?)\s*[A-Z]+\s*,", quota.output)
        if quota.returncode or not total or float(total[1]) <= 0 or "NaN" in quota.output:
            category = classify(quota.output)
            raise diagnosis("auth" if total or "NaN" in quota.output else category)
        self._listing("/")

    def _listing(self, path: str) -> tuple[str, tuple[int, int]]:
        listing = self._run("ls", path)
        counts = LIST_COUNTS.findall(listing.output)
        heading = re.compile(r"^当前目录:[ \t]*" + re.escape(path) + r"[ \t]*$", re.M)
        if listing.returncode or not heading.search(listing.output) or len(counts) != 1:
            raise diagnosis(classify(listing.output))
        files, directories = counts[0]
        return listing.output, (int(files), int(directories))

    def list_directory(self, path: str) -> list[dict]:
        output, (files, directories) = self._listing(path)
        entries = []
        for size, display in LIST_ROW.findall(output):
            directory = size == "-"
            if directory != display.endswith("/"):
                raise diagnosis("client")
            name = display.removesuffix("/") if directory else display
            if "/" in name or any(ord(char) < 32 or 127 <= ord(char) <= 159 for char in name):
                raise diagnosis("client")
            entries.append(
                {"name": name, "directory": directory, "size": None if directory else size}
            )
        if (
            len(entries) != files + directories
            or sum(e["directory"] for e in entries) != directories
        ):
            raise diagnosis("client")
        return sorted(entries, key=lambda item: (not item["directory"], item["name"].casefold()))

    def interactive(self, command: str) -> None:
        try:
            process = subprocess.run([self.binary, command], env=self._env(), check=False)
        except OSError:
            raise diagnosis("client") from None
        if process.returncode:
            raise diagnosis("client")

    def logout(self) -> None:
        result = self._run("logout", "-y")
        if result.returncode or not re.search(
            r"(?m)^(?:退出用户成功,|未设置任何百度帐号, 不能退出)", result.output
        ):
            raise diagnosis("client")

    def cookie_login(self, cookie: str) -> None:
        help_text = self._run("login", "--help")
        if not re.search(r"(?m)^\s*--cookies\s", help_text.output):
            raise BackupError("dependency", "当前版本的 BaiduPCS-Go 不支持 --cookies。")
        result = self._run("login", "--cookies=" + cookie, timeout=45, private_output=True)
        category = classify(result.output)
        if result.returncode or category != "client" or "百度帐号登录成功:" not in result.output:
            raise diagnosis(category)

    def ensure_directory(self, remote: str) -> None:
        result = self._run("mkdir", remote)
        if not result.returncode and f"创建目录成功: {remote}" in result.output.splitlines():
            return
        category = classify(result.output)
        if category in {"auth", "cookie", "network", "limited", "quota"}:
            raise diagnosis(category)
        meta = self._run("meta", remote)
        expected = re.compile(r"^\s*目录路径\s+" + re.escape(remote) + r"\s*$", re.M)
        if not meta.returncode and re.search(r"^\s*类型\s+目录\s*$", meta.output, re.M):
            if expected.search(meta.output):
                return
        if "代码: 31061" in result.output or "文件路径" in meta.output:
            raise diagnosis("conflict")
        meta_category = classify(meta.output)
        raise diagnosis(meta_category if meta_category != "client" else category)

    def upload(
        self, files: Sequence[Path], remote: str, parallel: int, load: int, norapid: bool
    ) -> tuple[set[str], Optional[BackupError]]:
        args = ["upload", "-p", str(parallel), "-l", str(load), "--retry", "0", "--policy", "skip"]
        if norapid:
            args.append("--norapid")
        args.extend(str(path) for path in files)
        result = self._run(*args, remote, timeout=24 * 3600)
        receipts = set(RECEIPT.findall(result.output))
        diagnostics = "\n".join(
            line
            for line in result.output.splitlines()
            if not RECEIPT.fullmatch(line)
            and "加入上传队列:" not in line
            and "准备上传:" not in line
        )
        category = classify(diagnostics)
        if category == "client":
            if re.search(r"已存在.*跳过|目标已存在", diagnostics):
                category = "conflict"
            elif not result.returncode and len(receipts) == len(files):
                return receipts, None
            else:
                category = "unconfirmed"
        return receipts, diagnosis(category)
