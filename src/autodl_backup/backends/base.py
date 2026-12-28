from pathlib import Path
from typing import Optional, Protocol, Sequence

from ..errors import BackupError


class Backend(Protocol):
    def auth_status(self) -> None: ...
    def ensure_directory(self, remote: str) -> None: ...
    def upload(
        self, files: Sequence[Path], remote: str, parallel: int, load: int, norapid: bool
    ) -> tuple[set[str], Optional[BackupError]]: ...
