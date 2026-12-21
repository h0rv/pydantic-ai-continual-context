"""Immutable tool output, addressed independently of the active history."""

from __future__ import annotations

import asyncio
import sqlite3
from collections.abc import Generator, Sequence
from contextlib import closing, contextmanager
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import Annotated, Protocol

from pydantic import BaseModel, Field, NonNegativeInt
from pydantic.dataclasses import dataclass as validated

ContentRef = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class ArchiveEntry(BaseModel, frozen=True, extra="forbid", strict=True):
    """Only text is writable. The reference is always derived from the content."""

    text: str

    @property
    def ref(self) -> str:
        return reference(self.text)


@validated(frozen=True, slots=True)
class Scope:
    conversation_id: str
    user_id: str | None = None

    def __post_init__(self) -> None:
        if not self.conversation_id:
            raise ValueError("A conversation ID is required")


@validated(frozen=True, slots=True)
class Page:
    text: str
    next_page: NonNegativeInt | None


class Archive(Protocol):
    """A successful write must make every output readable before it returns."""

    async def save(self, scope: Scope, outputs: Sequence[ArchiveEntry]) -> None: ...

    async def read(self, scope: Scope, ref: str, page: int = 0) -> Page | None: ...

    async def delete(self, scope: Scope) -> None: ...


def reference(text: str) -> str:
    return sha256(text.encode()).hexdigest()


# Fixed on-disk format. Paging by characters avoids splitting UTF-8 sequences.
PAGE_SIZE = 4096


@dataclass(frozen=True, slots=True)
class SQLiteArchive:
    """File-backed SQLite archive. Each operation owns its connection."""

    path: Path

    def __post_init__(self) -> None:
        if str(self.path) == ":memory:":
            raise ValueError("Use a persistent SQLite file, not :memory:")

    @contextmanager
    def _connect(self) -> Generator[sqlite3.Connection]:
        # Tool results may contain private data. SQLite otherwise uses 0644
        # under a common umask. Do not change permissions on existing files.
        try:
            self.path.touch(mode=0o600, exist_ok=False)
        except FileExistsError:
            pass
        # Run schema discovery outside the write transaction. Otherwise two
        # readers can deadlock while trying to upgrade their shared locks.
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS context_pages (
                user_id TEXT NOT NULL, conversation_id TEXT NOT NULL,
                ref TEXT NOT NULL, page INTEGER NOT NULL, body TEXT NOT NULL,
                PRIMARY KEY (user_id, conversation_id, ref, page)
            ) WITHOUT ROWID""")
            db.commit()
            with db:
                yield db

    async def save(self, scope: Scope, outputs: Sequence[ArchiveEntry]) -> None:
        await asyncio.to_thread(self._save, scope, tuple(outputs))

    def _save(self, scope: Scope, outputs: Sequence[ArchiveEntry]) -> None:
        with self._connect() as db:
            for entry in outputs:
                ref, text = entry.ref, entry.text
                db.executemany(
                    """INSERT INTO context_pages VALUES (?, ?, ?, ?, ?)
                       ON CONFLICT DO NOTHING""",
                    (
                        (*_key(scope), ref, i // PAGE_SIZE, text[i : i + PAGE_SIZE])
                        for i in range(0, max(1, len(text)), PAGE_SIZE)
                    ),
                )

    async def read(self, scope: Scope, ref: str, page: int = 0) -> Page | None:
        if not 0 <= page < 2**63:
            return None
        return await asyncio.to_thread(self._read, scope, ref, page)

    def _read(self, scope: Scope, ref: str, page: int) -> Page | None:
        with self._connect() as db:
            rows = db.execute(
                """SELECT page, body FROM context_pages
                   WHERE user_id=? AND conversation_id=? AND ref=? AND page>=?
                   ORDER BY page LIMIT 2""",
                (*_key(scope), ref, page),
            ).fetchall()
        if not rows or rows[0][0] != page:
            return None
        return Page(rows[0][1], page + 1 if len(rows) == 2 else None)

    async def delete(self, scope: Scope) -> None:
        """Remove the archive for a conversation when its history is deleted."""
        await asyncio.to_thread(self._delete, scope)

    def _delete(self, scope: Scope) -> None:
        with self._connect() as db:
            db.execute(
                "DELETE FROM context_pages WHERE user_id=? AND conversation_id=?",
                _key(scope),
            )


def _key(scope: Scope) -> tuple[str, str]:
    # SQL NULLs are distinct in unique indexes. Keep anonymous and empty IDs distinct too.
    return (
        "anonymous" if scope.user_id is None else "user:" + scope.user_id,
        scope.conversation_id,
    )
