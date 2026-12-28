import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from pip._vendor.distlib.scripts import ScriptMaker


@pytest.fixture
def cli(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    remote = tmp_path / "remote"
    remote.mkdir()
    state = tmp_path / "state"
    fixture = Path(__file__).resolve().parents[1] / "fixtures"
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    maker = ScriptMaker(str(fixture), str(bin_dir))
    (binary,) = maker.make("fake_pcs.py")
    environment = dict(
        os.environ,
        AUTODL_BACKUP_STATE_DIR=str(state),
        AUTODL_BACKUP_PCS=str(binary),
        AUTODL_BACKUP_PCS_CONFIG_DIR=str(state / "pcs"),
        FAKE_PCS_REMOTE=str(remote),
        PYTHONUTF8="1",
    )

    def run(*args, scenario="", check=True):
        return subprocess.run(
            [sys.executable, "-m", "autodl_backup", *args],
            capture_output=True,
            encoding="utf-8",
            timeout=35,
            check=check,
            env=dict(environment, FAKE_PCS_SCENARIO=scenario),
        )

    return run, source, remote, state


def test_web_respects_explicit_backend_path(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTODL_BACKUP_PCS", str(tmp_path / "missing-client"))
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "autodl_backup",
            "web",
            "--install-backend",
            "--source",
            str(tmp_path),
        ],
        capture_output=True,
        timeout=10,
    )
    assert result.returncode == 1
    assert b"AUTODL_BACKUP_PCS" in result.stderr


def test_foreground_preserves_paths_and_exclusions(cli):
    run, source, remote, _ = cli
    hidden = source / ".hidden research"
    hidden.mkdir()
    (hidden / "二级").mkdir()
    data = hidden / "二级" / "模型 [a] & (b).pt"
    data.write_bytes(b"example")
    (hidden / "empty").mkdir()
    (source / "omit.log").write_text("log")
    (source / "pcs_config.json").write_text("mock config marker")
    preview = run("scan", "--source", str(source), "--paths", "--exclude", "*.log").stdout
    assert data.name in preview
    assert "omit.log" not in preview and "pcs_config.json" not in preview
    run(
        "backup",
        "--source",
        str(source),
        "--destination",
        "/back up/run",
        "--exclude",
        "*.log",
        "--load",
        "4",
    )
    assert (remote / "back up" / "run" / data.relative_to(source)).read_bytes() == b"example"
    assert (remote / "back up" / "run" / ".hidden research" / "empty").is_dir()
    assert not (remote / "back up" / "run" / "pcs_config.json").exists()
    assert json.loads(run("status").stdout)["confirmed_bytes"] == 7


def test_partial_batch_retries_only_missing_receipts(cli):
    run, source, remote, _ = cli
    (source / "a.txt").write_text("a")
    (source / "b.txt").write_text("b")
    run("backup", "--source", str(source), "--load", "4", scenario="flaky")
    state = json.loads(run("status").stdout)
    assert state["success"] == 2
    assert state["failed"] == 0
    assert (remote / "AutoDL_Backup" / "b.txt").read_text() == "b"


@pytest.mark.parametrize("scenario", ["unauthorized", "zero_quota"])
def test_auth_checks_exit_zero_false_positives(cli, scenario):
    run, _, _, _ = cli
    result = run("auth-status", scenario=scenario, check=False)
    assert result.returncode == 1
    assert "mock" not in result.stderr


@pytest.mark.parametrize(
    ("scenario", "terminal", "failed"), [("queued", "FAILED", 1), ("expired", "PAUSED", 0)]
)
def test_queue_is_not_a_receipt_and_client_diagnostics_stay_private(
    cli, scenario, terminal, failed
):
    run, source, remote, state_dir = cli
    (source / "a.png").write_bytes(b"png")
    result = run("backup", "--source", str(source), "--load", "4", scenario=scenario, check=False)
    assert result.returncode == 1
    status = json.loads(run("status").stdout)
    assert status["status"] == terminal and status["failed"] == failed and status["success"] == 0
    assert not (remote / "AutoDL_Backup" / "a.png").exists()
    diagnostic = (state_dir / (status["id"] + ".log")).read_text(encoding="utf-8")
    assert "TEST_PRIVATE_DIAGNOSTIC" not in result.stdout + result.stderr + diagnostic


def test_existing_same_size_file_is_conflict(cli):
    run, source, remote, _ = cli
    (source / "a.txt").write_text("A")
    destination = remote / "AutoDL_Backup"
    destination.mkdir()
    (destination / "a.txt").write_text("B")
    result = run("backup", "--source", str(source), "--load", "4", check=False)
    assert result.returncode == 1
    status = json.loads(run("status").stdout)
    assert "conflict" in run("report", status["id"]).stdout
    assert (destination / "a.txt").read_text() == "B"


def test_detached_process_duplicate_status_and_follow(cli):
    run, source, _, _ = cli
    (source / "model.pt").write_bytes(b"checkpoint")
    run("backup", "--source", str(source), "--background", "--load", "4", scenario="slow")
    duplicate = run("backup", "--source", str(source), "--load", "4", check=False)
    assert duplicate.returncode == 1
    assert "已有任务" in duplicate.stderr
    assert "客户端成功回执" in run("logs", "--follow").stdout
    task = json.loads(run("status").stdout)
    assert task["status"] == "SUCCESS" and task["pid"] > 0


def test_zero_byte_file_is_reported_when_client_cannot_upload_it(cli):
    run, source, _, _ = cli
    (source / "empty.txt").touch()
    result = run("backup", "--source", str(source), "--load", "4", check=False)
    assert result.returncode == 1
    task = json.loads(run("status").stdout)
    assert "empty.txt" in run("report", task["id"]).stdout


def test_console_version_and_doctor_json(cli):
    run, source, _, _ = cli
    assert run("--version").stdout.strip() == "AutoDL-Backup 0.1.0"
    report = json.loads(run("doctor", "--source", str(source), "--offline").stdout)
    assert report["client_version"] == "v4.0.2"
    assert report["upload_flags_supported"]
    assert report["disks"][0]["total"] > 0


def test_pause_background_job(cli):
    run, source, _, _ = cli
    (source / "sample.png").write_bytes(b"data")
    run("backup", "--source", str(source), "--background", "--load", "4", scenario="slow")
    task = json.loads(run("status").stdout)
    run("pause", task["id"])
    run("logs", task["id"], "--follow")
    assert json.loads(run("status", task["id"]).stdout)["status"] == "PAUSED"
