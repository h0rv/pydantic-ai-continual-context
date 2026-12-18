"""Local immutable files under an application-owned directory."""

import os
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile

from pydantic_ai_continual_context.objects import _REF, _ObjectArchive


@dataclass(frozen=True, slots=True)
class FileArchive(_ObjectArchive):
    """Store private UTF-8 files on a filesystem that supports hard links."""

    root: Path

    def _directory(self, directory: str) -> Path:
        path = self.root / directory
        if path.is_symlink():
            raise OSError("Archive directory cannot be a symbolic link")
        return path

    def _create(self, directory: str, ref: str, data: bytes) -> bool:
        path = self._directory(directory)
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        path.mkdir(mode=0o700, exist_ok=True)
        # Publish only complete files, without replacing a concurrent writer.
        with NamedTemporaryFile(
            dir=path, prefix=".pending-", delete_on_close=False
        ) as tmp:
            tmp.write(data)
            tmp.flush()
            os.fsync(tmp.fileno())
            tmp.close()
            try:
                os.link(tmp.name, path / ref)
            except FileExistsError:
                return False
        return True

    def _get(self, directory: str, ref: str) -> bytes | None:
        path = self._directory(directory) / ref
        if path.is_symlink():
            raise OSError("Archive file cannot be a symbolic link")
        try:
            return path.read_bytes()
        except FileNotFoundError:
            return None

    def _delete(self, directory: str) -> None:
        path = self._directory(directory)
        try:
            empty = True
            for entry in path.iterdir():
                if _REF.fullmatch(entry.name) or entry.name.startswith(".pending-"):
                    entry.unlink(missing_ok=True)
                else:
                    empty = False
            if empty:
                path.rmdir()
        except FileNotFoundError:
            pass
