"""Local immutable files under an application-owned directory."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from pydantic_ai_context_management.objects import _MAX_BYTES, _PAGE, _ObjectArchive

_PENDING = re.compile(r"\.pending-[0-9a-f]{32}")


@dataclass(frozen=True, slots=True)
class FileArchive(_ObjectArchive):
    """Store private pages on a filesystem that supports hard links."""

    root: Path

    def _directory(self, directory: str) -> Path:
        path = self.root / directory
        if path.is_symlink():
            raise OSError("Archive directory cannot be a symbolic link")
        return path

    def _create(self, directory: str, name: str, data: bytes) -> bool:
        path = self._directory(directory)
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        path.mkdir(mode=0o700, exist_ok=True)
        pending = path / f".pending-{uuid4().hex}"
        fd = os.open(pending, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(fd, "wb") as tmp:
                tmp.write(data)
                tmp.flush()
                os.fsync(tmp.fileno())
            try:
                os.link(pending, path / name)
            except FileExistsError:
                return False
            return True
        finally:
            pending.unlink(missing_ok=True)

    def _get(self, directory: str, name: str) -> bytes | None:
        path = self._directory(directory) / name
        if path.is_symlink():
            raise OSError("Archive file cannot be a symbolic link")
        try:
            with path.open("rb") as file:
                return file.read(_MAX_BYTES + 1)
        except FileNotFoundError:
            return None

    def _delete(self, directory: str) -> None:
        path = self._directory(directory)
        try:
            empty = True
            for entry in path.iterdir():
                if _PAGE.fullmatch(entry.name) or _PENDING.fullmatch(entry.name):
                    entry.unlink(missing_ok=True)
                else:
                    empty = False
            if empty:
                path.rmdir()
        except FileNotFoundError:
            pass
