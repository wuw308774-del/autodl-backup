import json
import os
import subprocess
import sys
import time
from contextlib import contextmanager
from http.client import HTTPConnection
from pathlib import Path
from urllib.parse import quote, urlsplit

from pip._vendor.distlib.scripts import ScriptMaker


@contextmanager
def web_instance(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    remote = tmp_path / "remote"
    remote.mkdir()
    state = tmp_path / "state"
    fixture = Path(__file__).resolve().parents[1] / "fixtures"
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (binary,) = ScriptMaker(str(fixture), str(bin_dir)).make("fake_pcs.py")
    env = dict(
        os.environ,
        AUTODL_BACKUP_STATE_DIR=str(state),
        AUTODL_BACKUP_PCS_CONFIG_DIR=str(state / "pcs"),
        AUTODL_BACKUP_PCS=str(binary),
        FAKE_PCS_REMOTE=str(remote),
        FAKE_PCS_SCENARIO="login_required",
        PYTHONUTF8="1",
        PYTHONUNBUFFERED="1",
    )
    with subprocess.Popen(
        [
            sys.executable,
            "-m",
            "autodl_backup",
            "web",
            "--install-backend",
            "--source",
            str(source),
            "--port",
            "0",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        env=env,
    ) as process:
        try:
            assert process.stdout is not None
            url = process.stdout.readline().strip()
            assert url.startswith("http://127.0.0.1:"), url
            yield url, source, remote, state
        finally:
            process.terminate()
            process.wait(timeout=10)


def test_web_login_browse_and_transfer(tmp_path):
    with web_instance(tmp_path) as (url, source, remote, state):
        sample = source / "实验样本"
        sample.mkdir()
        (sample / "model.bin").write_bytes(b"proof")
        (source / "pcs_config.json").write_text("excluded marker")
        cloud = remote / "工作备份"
        cloud.mkdir()
        (cloud / "<日记>.txt").write_bytes(b"test") if os.name != "nt" else (
            cloud / "A & B.txt"
        ).write_bytes(b"test")
        endpoint = urlsplit(url)
        origin = "http://" + endpoint.netloc
        headers = {"Authorization": "Bearer " + endpoint.fragment.removeprefix("access=")}

        def request(method, path, payload=None, extra=None):
            with_connection = HTTPConnection(endpoint.hostname, endpoint.port, timeout=10)
            try:
                request_headers = dict(headers, Origin=origin, **(extra or {}))
                if payload is not None:
                    request_headers["Content-Type"] = "application/json"
                    payload = json.dumps(payload)
                with_connection.request(method, path, payload, request_headers)
                response = with_connection.getresponse()
                data = response.read()
                if response.getheader("Content-Type") == "application/json":
                    data = json.loads(data)
                return response.status, data
            finally:
                with_connection.close()

        assert request("GET", "/")[0] == 200
        assert request("GET", "/app.js")[0] == 200
        assert request("GET", "/api/local", extra={"Host": "example.invalid"})[0] == 403
        saved = headers.pop("Authorization")
        assert request("GET", "/api/local")[0] == 401
        headers["Authorization"] = saved
        assert request("GET", "/api/local?path=..")[0] == 400
        status, listing = request("GET", "/api/local")
        assert status == 200
        assert listing["entries"] == [{"name": sample.name, "directory": True, "size": None}]
        assert request("POST", "/api/connect", {})[0] == 422
        assert request("POST", "/api/connect", {"cookie": "synthetic"})[0] == 400
        request_origin = HTTPConnection(endpoint.hostname, endpoint.port, timeout=10)
        request_origin.request(
            "POST",
            "/api/connect",
            "{}",
            dict(headers, Origin="http://example.invalid", **{"Content-Type": "application/json"}),
        )
        assert request_origin.getresponse().status == 403
        request_origin.close()

        cookie = "BDUSS=" + "simulated-test-value"
        status, root_listing = request(
            "POST", "/api/connect", {"cookie": cookie, "acknowledged": True}
        )
        assert status == 200
        assert root_listing["entries"] == [{"name": cloud.name, "directory": True, "size": None}]
        status, remote_listing = request("GET", "/api/remote?path=" + quote("/" + cloud.name))
        assert status == 200 and remote_listing["entries"][0]["size"] == "4B"
        dest = "/" + cloud.name + "/run 1"
        response = request("POST", "/api/mkdir", {"parent": "/" + cloud.name, "name": "run 1"})
        assert response == (200, {"entries": [], "path": dest})
        status, task = request("POST", "/api/backup", {"source": sample.name, "destination": dest})
        assert status == 200
        deadline = time.monotonic() + 45
        while time.monotonic() < deadline:
            result = request("GET", "/api/tasks")[1]["tasks"][0]
            if result["status"] not in {"RUNNING", "PENDING"}:
                break
            time.sleep(0.25)
        assert result["status"] == "SUCCESS"
        assert result["success"] == 1
        assert (cloud / "run 1" / "model.bin").read_bytes() == b"proof"
        assert cookie not in (state / (task["id"] + ".log")).read_text(encoding="utf-8")
