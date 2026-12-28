import json
import os
import signal
import sqlite3
import subprocess
import sys
import time
import warnings
from contextlib import closing, contextmanager
from dataclasses import asdict
from datetime import datetime
from getpass import GetPassWarning, getpass
from importlib.metadata import version
from pathlib import Path
from typing import Iterator, List, Optional

import typer
from rich.console import Console
from rich.table import Table

from .authentication import validate_cookie
from .backends.baidu import BaiduPCSBackend
from .config import Settings, choose_source
from .detector import detect
from .errors import BackupError
from .installer import install
from .planner import make_plan
from .scanner import remote_destination
from .scanner import scan as scan_source
from .task_manager import TaskStore, auth_lock
from .transfer import PAUSING, run_direct

app = typer.Typer(
    no_args_is_help=True,
    invoke_without_command=True,
    pretty_exceptions_enable=False,
    add_completion=False,
)
console = Console(highlight=False, markup=False)
stderr = Console(stderr=True, highlight=False, markup=False)


@contextmanager
def command_errors() -> Iterator[None]:
    try:
        yield
    except BackupError as exc:
        stderr.print(exc.message)
        raise typer.Exit(1) from None
    except (OSError, sqlite3.Error):
        stderr.print("无法访问本地目录、任务数据库或客户端。请检查权限和磁盘空间。")
        raise typer.Exit(1) from None


@app.callback()
def root(show_version: bool = typer.Option(False, "--version", is_eager=True)) -> None:
    """在 AutoDL 和 Linux 服务器上备份科研数据。"""
    if show_version:
        console.print("AutoDL-Backup " + version("autodl-backup"))
        raise typer.Exit()


@app.command()
def doctor(
    source: Optional[Path] = typer.Option(None, "--source"),
    offline: bool = typer.Option(False, "--offline", help="跳过百度服务 TCP 连通性检查。"),
) -> None:
    """检测系统、资源和上传客户端。"""
    with command_errors():
        settings = Settings.load()
        if source is not None:
            source = choose_source(source)
        report = detect(settings, source, not offline)
        if settings.binary:
            try:
                with _profile(settings) as backend:
                    report["client_version"], report["upload_flags_supported"] = (
                        backend.capabilities()
                    )
            except BackupError as exc:
                report["client_check"] = exc.message
        console.print(json.dumps(report, ensure_ascii=False, indent=2), soft_wrap=True)


@app.command()
def scan(
    source: Optional[Path] = typer.Option(None, "--source"),
    exclude: Optional[List[str]] = typer.Option(None, "--exclude"),
    paths: bool = typer.Option(False, "--paths", help="列出每个入选文件及目录。"),
) -> None:
    """统计并预览备份范围。"""
    with command_errors():
        settings = Settings.load()
        inventory = scan_source(choose_source(source), tuple(exclude or ()), settings.protected)
        console.print(
            f"{len(inventory.files)} 个文件，{len(inventory.directories)} 个目录，"
            f"共 {inventory.bytes:,} 字节。"
        )
        console.print(
            f"排除 {inventory.excluded} 项，跳过 {inventory.links} 个链接、{inventory.special} 个特殊文件。"
        )
        for title, counter in (
            ("目录（一级和二级，字节）", inventory.directory_bytes),
            ("文件后缀", inventory.extensions),
            ("用途", inventory.kinds),
            ("大小区间", inventory.sizes),
        ):
            console.print(title)
            for key, count in sorted(counter.items()):
                console.print(repr(key) if any(ord(ch) < 32 for ch in key) else key, count)
        if paths:
            for relative in inventory.directories:
                console.print(repr(relative) + "/")
            for entry in inventory.files:
                console.print(repr(entry.relative))


@app.command()
def plan(
    source: Optional[Path] = typer.Option(None, "--source"),
    exclude: Optional[List[str]] = typer.Option(None, "--exclude"),
) -> None:
    """根据已扫描文件和资源给出直接上传参数。"""
    with command_errors():
        settings = Settings.load()
        inventory = scan_source(choose_source(source), tuple(exclude or ()), settings.protected)
        console.print(
            json.dumps(asdict(make_plan(inventory)), ensure_ascii=False, indent=2), soft_wrap=True
        )


@contextmanager
def _profile(settings: Settings) -> Iterator[BaiduPCSBackend]:
    backend = BaiduPCSBackend(settings)
    settings.prepare_auth()
    with auth_lock(settings.auth):
        yield backend


@app.command("install-backend")
def install_backend(yes: bool = typer.Option(False, "--yes")) -> None:
    """从已核对 SHA-256 的上游发行包安装 BaiduPCS-Go。"""
    if not yes and not typer.confirm("从 GitHub 上游下载并安装到 AutoDL-Backup 的本地目录？"):
        raise typer.Abort()
    with command_errors():
        console.print(str(install(Settings.load())))


def _cookie() -> str:
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", GetPassWarning)
            cookie = getpass("百度网盘 Cookie（隐藏输入）> ")
    except (GetPassWarning, EOFError):
        raise BackupError("cookie", "当前终端无法安全地隐藏输入。请在交互式终端运行。") from None
    return validate_cookie(cookie)


@app.command()
def login(
    method: str = typer.Option("existing", "--method", help="existing、interactive 或 cookie。"),
) -> None:
    """复用隔离配置中的会话，或主动启动上游登录。"""
    with command_errors(), _profile(Settings.load()) as backend:
        if method == "cookie":
            stderr.print("上游通过进程参数接收 Cookie，登录期间同用户或管理员可能读取它。")
            if not typer.confirm("继续使用 Cookie 登录？"):
                raise typer.Abort()
            backend.cookie_login(_cookie())
        elif method == "interactive":
            backend.interactive("login")
        elif method != "existing":
            raise BackupError("options", "--method 支持 existing、interactive 或 cookie。")
        backend.auth_status()
        console.print("登录有效，配额和网盘根目录可访问。")


@app.command("auth-status")
def auth_status() -> None:
    """检查当前账号、网盘配额和根目录访问。"""
    login("existing")


@app.command("switch-account")
def switch_account() -> None:
    """切换隔离配置中的已登录账号。"""
    with command_errors(), _profile(Settings.load()) as backend:
        backend.interactive("su")
        backend.auth_status()
        console.print("当前账号已通过网盘访问检查。")


@app.command()
def logout(yes: bool = typer.Option(False, "--yes")) -> None:
    """从隔离配置退出当前账号。"""
    if not yes and not typer.confirm("退出当前网盘账号？"):
        raise typer.Abort()
    with command_errors(), _profile(Settings.load()) as backend:
        backend.logout()
        console.print("已退出当前会话。")


def _execute(settings: Settings, store: TaskStore, task_id: str, background: bool) -> bool:
    store.start(task_id)
    task = store.get(task_id)
    log_file = store.log_path(task_id)

    def log(message: str) -> None:
        with log_file.open("a", encoding="utf-8") as output:
            output.write(f"{datetime.now().astimezone().isoformat(timespec='seconds')} {message}\n")
        if not background:
            console.print(message)

    try:
        log("开始扫描备份范围。")
        options = json.loads(task["options"])
        inventory = scan_source(Path(task["source"]), tuple(options["exclude"]), settings.protected)
        if store.pausing(task_id):
            raise BackupError("pause", "任务已暂停。")
        config = make_plan(inventory)
        with _profile(settings) as backend:
            client, supported = backend.capabilities()
            if not supported:
                raise BackupError("dependency", "客户端缺少安全上传所需的参数。请运行 doctor。")
            log(f"客户端版本 {client}。")
            run_direct(
                backend,
                store,
                task_id,
                inventory,
                task["destination"],
                options["parallel"] or config.parallel,
                options["load"] or config.load,
                options["retries"],
                options["norapid"],
                log,
            )
        log("直接上传任务完成。所有文件均收到了客户端成功回执。")
        store.finish(task_id, "SUCCESS")
        return True
    except (BackupError, OSError, sqlite3.Error, KeyboardInterrupt) as exc:
        if isinstance(exc, BackupError):
            category, message = exc.category, exc.message
        elif isinstance(exc, KeyboardInterrupt):
            category, message = "pause", "任务已停止。"
        else:
            category, message = "local_io", "本地读写失败，请检查权限和磁盘空间。"
        paused = category in PAUSING | {"pause", "circuit"}
        try:
            log(message)
        finally:
            store.finish(task_id, "PAUSED" if paused else "FAILED", category)
        return False


def _launch(settings: Settings, store: TaskStore, task_id: str) -> None:
    env = dict(
        os.environ,
        AUTODL_BACKUP_STATE_DIR=str(settings.state),
        AUTODL_BACKUP_PCS_CONFIG_DIR=str(settings.auth),
    )
    if settings.binary:
        env["AUTODL_BACKUP_PCS"] = settings.binary
    flags = (
        {"creationflags": subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP}
        if os.name == "nt"
        else {"start_new_session": True}
    )
    try:
        with store.log_path(task_id).open("ab") as output:
            process = subprocess.Popen(
                [sys.executable, "-m", "autodl_backup", "_worker", task_id],
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=output,
                env=env,
                **flags,
            )
    except OSError:
        store.finish(task_id, "FAILED", "startup")
        raise BackupError("startup", "无法启动后台任务。") from None
    store.set_pid(task_id, process.pid)


@app.command()
def backup(
    source: Optional[Path] = typer.Option(None, "--source"),
    destination: str = typer.Option("/AutoDL_Backup", "--destination"),
    mode: str = typer.Option("direct", "--mode", help="direct 或 auto（MVP 选择直接上传）。"),
    exclude: Optional[List[str]] = typer.Option(None, "--exclude"),
    parallel: Optional[int] = typer.Option(None, "--parallel", min=1, max=16),
    load: Optional[int] = typer.Option(None, "--load", min=1, max=16),
    retries: int = typer.Option(2, "--retries", min=0, max=5),
    rapid: bool = typer.Option(False, "--rapid", help="允许上游尝试秒传。"),
    background: bool = typer.Option(False, "--background"),
) -> None:
    """直接上传源目录内容到指定的网盘目录。"""
    with command_errors():
        if mode not in {"auto", "direct"}:
            raise BackupError("options", "第一阶段提供 direct 和 auto，均执行直接上传。")
        settings = Settings.load()
        BaiduPCSBackend(settings)
        source = choose_source(source)
        remote = remote_destination(destination)
        options = dict(
            exclude=exclude or [], parallel=parallel, load=load, retries=retries, norapid=not rapid
        )
        with closing(TaskStore(settings.state)) as store:
            task_id = store.reserve(source, remote, options)
            console.print(f"任务 {task_id}")
            if background:
                _launch(settings, store, task_id)
            elif not _execute(settings, store, task_id, False):
                raise typer.Exit(1)


def _stop(_signum: int, _frame: object) -> None:
    raise KeyboardInterrupt


@app.command("_worker", hidden=True)
def worker(task_id: str) -> None:
    signal.signal(signal.SIGTERM, _stop)
    with command_errors():
        settings = Settings.load()
        with closing(TaskStore(settings.state)) as store:
            store.log_path(task_id)
            if not _execute(settings, store, task_id, True):
                raise typer.Exit(1)


@app.command()
def tasks() -> None:
    """列出最近 50 个任务。"""
    with command_errors(), closing(TaskStore(Settings.load().state)) as store:
        table = Table("任务", "状态", "阶段", "已确认/总文件数", "PID", "网盘目录")
        for row in store.tasks():
            table.add_row(
                row["id"],
                row["status"],
                row["phase"],
                f"{row['success']}/{row['files']}",
                str(row["pid"] or ""),
                row["destination"],
            )
        console.print(table)


def _requested_task(store: TaskStore, task_id: Optional[str]) -> sqlite3.Row:
    if task_id is not None:
        return store.get(task_id)
    rows = store.tasks(limit=1)
    if not rows:
        raise BackupError("task", "还没有备份任务。")
    return rows[0]


@app.command()
def status(task_id: Optional[str] = typer.Argument(None)) -> None:
    """查看指定任务或最新任务的状态。"""
    with command_errors(), closing(TaskStore(Settings.load().state)) as store:
        row = dict(_requested_task(store, task_id))
        row.pop("options")
        row["pending"] = row["files"] - row["success"] - row["failed"]
        console.print(json.dumps(row, ensure_ascii=False, indent=2), soft_wrap=True)


@app.command()
def report(task_id: str) -> None:
    """列出失败文件、尝试次数和错误分类。"""
    with command_errors(), closing(TaskStore(Settings.load().state)) as store:
        row = store.get(task_id)
        console.print(
            f"任务 {task_id} {row['status']} 已确认 {row['success']}/{row['files']} 个，失败 {row['failed']} 个。"
        )
        for item in store.failed_items(task_id):
            console.print(item["relative"], item["attempts"], item["error"])


@app.command()
def pause(task_id: str) -> None:
    """在当前上传批次结束后暂停任务。"""
    with command_errors(), closing(TaskStore(Settings.load().state)) as store:
        store.request_pause(task_id)
        console.print("已请求暂停。")


@app.command()
def logs(
    task_id: Optional[str] = typer.Argument(None),
    follow: bool = typer.Option(False, "--follow", "-f"),
) -> None:
    """读取任务日志，可跟踪后台任务直到结束。"""
    with command_errors(), closing(TaskStore(Settings.load().state)) as store:
        row = _requested_task(store, task_id)
        task_id = row["id"]
        path = store.log_path(task_id)
        position = 0
        while True:
            active = store.get(task_id)["status"] in {"PENDING", "RUNNING"}
            if path.is_file():
                with path.open(encoding="utf-8") as stream:
                    stream.seek(position)
                    for line in stream:
                        sys.stdout.write(line)
                    position = stream.tell()
                sys.stdout.flush()
            if not follow or not active:
                return
            time.sleep(0.5)


@app.command("web")
def web(
    source: Optional[Path] = typer.Option(None, "--source", help="网页允许浏览的服务器目录。"),
    port: int = typer.Option(8765, "--port", min=0, max=65535),
    setup_backend: bool = typer.Option(
        False, "--install-backend", help="缺少 BaiduPCS-Go 时询问是否安装。"
    ),
) -> None:
    """启动可通过 SSH 隧道访问的备份工作台。"""
    from .web import serve

    with command_errors():
        root = choose_source(source)
        if setup_backend and not Settings.load().binary:
            if os.environ.get("AUTODL_BACKUP_PCS"):
                raise BackupError(
                    "dependency", "找不到 AUTODL_BACKUP_PCS 指定的客户端，请检查路径。"
                )
            install_backend(yes=False)
        serve(root, port, lambda url: console.print(url, soft_wrap=True))


def main() -> None:
    if os.name == "posix":
        os.umask(0o077)
    app()
