import hashlib
from pathlib import Path
from zipfile import ZipFile

import pytest

from autodl_backup import installer
from autodl_backup.config import Settings
from autodl_backup.errors import BackupError


def test_backend_install_verifies_digest_and_preserves_install(monkeypatch, tmp_path):
    state = tmp_path / "state"
    auth = tmp_path / "authentication"
    auth.mkdir()
    (auth / "marker").write_text("keep")
    asset = tmp_path / "asset.zip"
    with ZipFile(asset, "w") as package:
        package.writestr("release/BaiduPCS-Go", b"simulated executable")
    content = asset.read_bytes()

    def fetch(url: str, destination: Path) -> str:
        assert url.startswith("https://github.com/qjfoidnh/BaiduPCS-Go/releases/download/")
        destination.write_bytes(content)
        return hashlib.sha256(content).hexdigest()

    monkeypatch.setattr(installer.platform, "system", lambda: "Linux")
    monkeypatch.setattr(installer.platform, "machine", lambda: "x86_64")
    monkeypatch.setattr(installer, "_fetch", fetch)
    settings = Settings(state, auth, None)
    monkeypatch.setitem(installer.ASSETS, "x86_64", ("linux-amd64", "0" * 64))
    with pytest.raises(BackupError, match="SHA-256"):
        installer.install(settings)
    assert not (state / "bin" / "BaiduPCS-Go").exists()

    monkeypatch.setitem(
        installer.ASSETS, "x86_64", ("linux-amd64", hashlib.sha256(content).hexdigest())
    )
    target = installer.install(settings)
    assert target.read_bytes() == b"simulated executable"
    with pytest.raises(BackupError, match="已检测到"):
        installer.install(settings)
    assert (auth / "marker").read_text() == "keep"
