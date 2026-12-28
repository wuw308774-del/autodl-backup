from pathlib import Path

import pytest

from autodl_backup.detector import _cgroup_paths, _positive
from autodl_backup.errors import BackupError, classify
from autodl_backup.planner import make_plan
from autodl_backup.scanner import Inventory, remote_destination, scan


def test_scan_counts_two_levels_exclusions_and_links(tmp_path):
    nested = tmp_path / ".autodl" / "project" / "results"
    nested.mkdir(parents=True)
    (nested / "file.png").write_bytes(b"1234")
    (nested / "ignore.log").write_text("skip")
    protected = tmp_path / "private"
    protected.mkdir()
    (protected / "data").write_text("skip")
    links_created = True
    try:
        (nested / "loop").symlink_to(tmp_path, target_is_directory=True)
    except OSError:
        links_created = False
    inventory = scan(tmp_path, ("*.log",), (protected,))
    assert [item.relative for item in inventory.files] == [".autodl/project/results/file.png"]
    assert inventory.directory_bytes == {".autodl": 4, ".autodl/project": 4}
    assert inventory.links == int(links_created)
    assert inventory.excluded == 2


@pytest.mark.parametrize("path", ["abc", "/a/../b", "/a/*", "/a/[glob]", "/a//b"])
def test_invalid_destination(path):
    with pytest.raises(BackupError):
        remote_destination(path)


@pytest.mark.parametrize(
    ("output", "category"),
    [
        ("账号登录失败, 代码: 50052", "login_api"),
        ("BDUSS 有效性检测失败, 代码: 1", "cookie"),
        ("cookie: invalid byte", "cookie"),
        ("代码: -6", "auth"),
        ("获取目录下的文件列表失败, 代码: -9", "missing"),
        ("request timeout", "network"),
        ("代码: 429", "limited"),
        ("目录错误，代码: -9\n服务返回错误，代码: -6", "auth"),
    ],
)
def test_classified_diagnostics(output, category):
    assert classify(output) == category


def test_mountinfo_maps_nested_cgroups_and_v1():
    mounts = (
        "10 9 0:2 /tenant /sys/fs/cgroup rw - cgroup2 cgroup rw\n"
        "12 9 0:3 / /sys/fs/cgroup/cpu rw - cgroup cgroup rw,cpu,cpuacct"
    )
    groups = "0::/tenant/job\n2:cpu,cpuacct:/legacy"
    paths = list(_cgroup_paths(groups, mounts))
    assert ("", Path("/sys/fs/cgroup/job")) in paths
    assert ("", Path("/sys/fs/cgroup")) in paths
    assert ("cpu", Path("/sys/fs/cgroup/cpu/legacy")) in paths
    assert _positive("max") is None
    assert _positive(str(2**63)) is None


def test_low_memory_planner(monkeypatch, tmp_path):
    monkeypatch.setattr("autodl_backup.planner.effective_cpu", lambda: 64)
    monkeypatch.setattr("autodl_backup.planner.cgroup_limits", lambda: (0.5, 2 * 1024**3))
    plan = make_plan(Inventory(tmp_path))
    assert (plan.parallel, plan.load) == (2, 4)


def test_scan_1000_small_files(tmp_path):
    for i in range(1000):
        (tmp_path / f"{i}.jpg").write_bytes(b"image")
    inventory = scan(tmp_path, (), ())
    assert len(inventory.files) == 1000
    assert inventory.bytes == 5000
    assert inventory.kinds["图片/数据集"] == 1000
