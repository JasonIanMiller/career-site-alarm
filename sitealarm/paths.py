"""Where things are, and the only code that opens a file for writing.

Every write goes through Paths.writable(), which refuses anything outside the alarm's
own data folder. The config is yours: it is read in one quick read and never written.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

_LOCAL = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
_DATA = _LOCAL / "career-site-alarm"
_LOG_LIMIT = 2_000_000


class UnsafePath(RuntimeError):
    pass


@dataclass(frozen=True)
class Paths:
    data: Path = _DATA
    config: Path = _DATA / "site_alarm.toml"

    def __post_init__(self):
        parts = {part.casefold() for part in Path(self.data).resolve().parts}
        if parts & {"onedrive", "google drive", "my drive", "dropbox"}:      # a synced database can break
            raise UnsafePath(f"the data folder can't be {self.data}")

    @property
    def database(self) -> Path:
        return self.data / "alarm.sqlite"

    @property
    def last_mail(self) -> Path:
        return self.data / "mail_settings.json"

    def writable(self, name: str) -> Path:
        """A path inside the data folder, or an error."""
        root = Path(self.data).resolve()
        target = (root / name).resolve()
        if root != target and root not in target.parents:
            raise UnsafePath(f"{target} is outside the data folder")
        target.parent.mkdir(parents=True, exist_ok=True)
        return target

    def save(self, name: str, text: str) -> None:
        self.writable(name).write_text(text, encoding="utf-8")

    def log(self, line: str) -> None:
        path = self.writable("logs/alarm.log")
        if path.exists() and path.stat().st_size > _LOG_LIMIT:
            os.replace(path, self.writable("logs/alarm.old.log"))
        with open(path, "a", encoding="utf-8") as stream:
            stream.write(line + "\n")


class InstanceLock:
    """One copy at a time. The lock goes away with the process, so a crash can't leave it stuck."""

    def __init__(self, paths: Paths):
        self._path = paths.writable("alarm.lock")
        self._stream = None

    def acquire(self) -> bool:
        import msvcrt
        stream = open(self._path, "a+b")
        try:
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            stream.close()
            return False
        self._stream = stream
        return True

    def release(self) -> None:
        import msvcrt
        if self._stream is not None:
            self._stream.seek(0)
            msvcrt.locking(self._stream.fileno(), msvcrt.LK_UNLCK, 1)
            self._stream.close()
            self._stream = None


def read_once(path: Path) -> bytes:
    """Open, read, close at once, so your editor is never blocked from saving."""
    with open(path, "rb") as stream:
        return stream.read()
