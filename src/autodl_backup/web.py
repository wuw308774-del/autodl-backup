import errno
import json
import os
import secrets
import sqlite3
import stat
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from pathlib import Path
from typing import Callable
from urllib.parse import parse_qs, urlsplit

from .authentication import validate_cookie
from .cli import _launch, _profile
from .config import Settings
from .errors import BackupError
from .scanner import _excluded, _is_reparse_point, remote_destination, validate_remote_part
from .task_manager import TaskStore

STATIC = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.css": ("app.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
}
POLICY = (
    "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
    "base-uri 'none'; frame-ancestors 'none'; form-action 'none'"
)
PAYLOAD_LIMIT = 40_000


def _protected(path: Path, settings: Settings) -> bool:
    return any(path.is_relative_to(root) for root in settings.protected) or any(
        _excluded(part, "", ()) for part in path.parts
    )


def _local_path(root: Path, relative: str, settings: Settings) -> Path:
    path = Path(relative)
    if path.anchor or ".." in path.parts or (os.name == "nt" and ":" in relative):
        raise BackupError("path", "请选择浏览范围内的目录。")
    target = root / path
    try:
        resolved = target.resolve(strict=True)
    except (OSError, RuntimeError, ValueError):
        raise BackupError("path", "目录不存在或无法读取。") from None
    cursor = target
    while cursor != root:
        if cursor.is_symlink() or cursor.resolve() != cursor:
            raise BackupError("path", "请选择浏览范围内的普通目录。")
        cursor = cursor.parent
    if resolved != target or not resolved.is_dir() or _protected(resolved, settings):
        raise BackupError("path", "请选择浏览范围内的普通目录。")
    return resolved


def _browse_local(root: Path, relative: str, settings: Settings) -> dict:
    target = _local_path(root, relative, settings)
    protected = settings.protected
    entries = []
    with os.scandir(target) as listing:
        for entry in listing:
            path = Path(entry.path)
            if (
                path in protected
                or _excluded(entry.name, "", ())
                or entry.is_symlink()
                or _is_reparse_point(entry)
                or any(ord(char) < 32 or 127 <= ord(char) <= 159 for char in entry.name)
            ):
                continue
            try:
                info = entry.stat(follow_symlinks=False)
            except FileNotFoundError:
                continue
            directory = stat.S_ISDIR(info.st_mode)
            if directory or stat.S_ISREG(info.st_mode):
                entries.append(
                    {
                        "name": entry.name,
                        "directory": directory,
                        "size": None if directory else info.st_size,
                    }
                )
    entries.sort(key=lambda item: (not item["directory"], item["name"].casefold()))
    return {"root": str(root), "entries": entries}


def _field(payload: dict, name: str) -> str:
    value = payload.get(name)
    if not isinstance(value, str):
        raise BackupError("request", "请求缺少必需的文本字段。")
    return value


def _task_summary(row: sqlite3.Row) -> dict:
    return {
        name: row[name]
        for name in (
            "id",
            "source",
            "destination",
            "status",
            "phase",
            "files",
            "success",
            "failed",
            "confirmed_bytes",
            "bytes",
            "error",
        )
    }


def _handler(root: Path, token: str, host: str) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        server_version = "AutoDL-Backup"
        sys_version = ""

        def setup(self) -> None:
            self.request.settimeout(15)
            super().setup()

        def log_message(self, _format: str, *_args: object) -> None:
            # Query paths and authorization details belong in neither logs nor tracebacks.
            pass

        def _reply(self, status: int, content: bytes, media_type: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", media_type)
            self.send_header("Content-Length", str(len(content)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Security-Policy", POLICY)
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(content)

        def _json(self, status: int, payload: dict) -> None:
            body = json.dumps(payload, ensure_ascii=True).encode("ascii")
            self._reply(status, body, "application/json")

        def _request(self, post: bool) -> None:
            if self.headers.get_all("Host") != [host]:
                self._json(403, {"error": "请从 SSH 终端输出的本地地址访问。"})
                return
            try:
                url = urlsplit(self.path)
            except ValueError:
                self._json(400, {"error": "请求地址无效。"})
                return
            if not post and url.path in STATIC:
                name, media = STATIC[url.path]
                self._reply(
                    200,
                    files("autodl_backup.web_static").joinpath(name).read_bytes(),
                    media,
                )
                return
            header = self.headers.get("Authorization", "")
            if not secrets.compare_digest(header.encode("utf-8"), ("Bearer " + token).encode()):
                self._json(401, {"error": "访问链接已失效。请重新打开终端输出的地址。"})
                return
            if post:
                if self.headers.get("Origin") != "http://" + host:
                    self._json(403, {"error": "请求须来自当前备份工作台。"})
                    return
                if self.headers.get_content_type() != "application/json":
                    self._json(415, {"error": "请求格式必须是 JSON。"})
                    return
            try:
                if post:
                    size = int(self.headers.get("Content-Length", "0"))
                    if not 0 < size <= PAYLOAD_LIMIT:
                        self._json(413, {"error": "请求超出大小限制。"})
                        return
                    payload = json.loads(self.rfile.read(size))
                    if not isinstance(payload, dict):
                        raise ValueError
                    self._json(200, self._post(url.path, payload))
                else:
                    query = parse_qs(url.query, keep_blank_values=True, max_num_fields=4)
                    default = "/" if url.path == "/api/remote" else ""
                    path = query.get("path", [default])[0]
                    self._json(200, self._get(url.path, path))
            except BackupError as exc:
                statuses = {
                    "busy": 409,
                    "duplicate": 409,
                    "route": 404,
                    "auth": 422,
                    "cookie": 422,
                    "dependency": 503,
                    "network": 502,
                }
                self._json(
                    statuses.get(exc.category, 400),
                    {"error": exc.message, "category": exc.category},
                )
            except (ValueError, UnicodeError):
                self._json(400, {"error": "请求格式无效。"})
            except (BrokenPipeError, ConnectionResetError):
                return
            except (OSError, sqlite3.Error):
                self._json(500, {"error": "无法访问服务器目录或任务数据库。请检查权限和磁盘空间。"})

        def _get(self, route: str, path: str) -> dict:
            settings = Settings.load()
            if route == "/api/local":
                return _browse_local(root, path, settings)
            if route == "/api/remote":
                path = remote_destination(path)
                with _profile(settings) as backend:
                    return {"entries": backend.list_directory(path)}
            if route == "/api/tasks":
                with closing(TaskStore(settings.state)) as store:
                    return {"tasks": [_task_summary(row) for row in store.tasks(limit=20)]}
            raise BackupError("route", "请求的功能不存在。")

        def _post(self, route: str, payload: dict) -> dict:
            settings = Settings.load()
            if route == "/api/connect":
                with _profile(settings) as backend:
                    if "cookie" in payload:
                        if payload.get("acknowledged") is not True:
                            raise BackupError("request", "请先确认已了解 Cookie 的进程参数风险。")
                        backend.cookie_login(validate_cookie(_field(payload, "cookie")))
                    backend.auth_status()
                    return {"entries": backend.list_directory("/")}
            if route == "/api/mkdir":
                parent = remote_destination(_field(payload, "parent"))
                name = _field(payload, "name")
                if "/" in name:
                    raise BackupError("path", "请输入单个新目录名称。")
                validate_remote_part(name)
                path = parent.rstrip("/") + "/" + name
                with _profile(settings) as backend:
                    backend.ensure_directory(path)
                    return {"entries": backend.list_directory(path), "path": path}
            if route == "/api/backup":
                source = _local_path(root, _field(payload, "source"), settings)
                destination = remote_destination(_field(payload, "destination"))
                # Confirm the shared client is available before queuing a background job.
                with _profile(settings) as backend:
                    backend.auth_status()
                options = dict(exclude=[], parallel=None, load=None, retries=2, norapid=True)
                with closing(TaskStore(settings.state)) as store:
                    task_id = store.reserve(source, destination, options)
                    _launch(settings, store, task_id)
                    return {"id": task_id}
            raise BackupError("route", "请求的功能不存在。")

        def do_GET(self) -> None:
            self._request(False)

        def do_POST(self) -> None:
            self._request(True)

    return Handler


def serve(root: Path, port: int, show_url: Callable[[str], None]) -> None:
    if _protected(root, Settings.load()):
        raise BackupError("source", "浏览根目录属于默认排除范围。")
    token = secrets.token_urlsafe(32)
    try:
        server = ThreadingHTTPServer(("127.0.0.1", port), BaseHTTPRequestHandler)
    except OSError as exc:
        if exc.errno == errno.EADDRINUSE:
            raise BackupError("port", f"端口 {port} 已被占用。请用 --port 指定其他端口。") from exc
        raise
    with server:
        host = f"127.0.0.1:{server.server_port}"
        server.RequestHandlerClass = _handler(root, token, host)
        show_url(f"http://{host}/#access={token}")
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            return
