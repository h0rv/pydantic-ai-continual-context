import asyncio
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from pydantic_ai_context_management import Page, Scope, SQLiteArchive
from pydantic_ai_context_management.archive import ArchiveEntry, reference

pytestmark = pytest.mark.asyncio


async def test_concurrent_replay_and_paging(tmp_path: Path) -> None:
    path = tmp_path / "archive.db"
    scope = Scope("conversation")
    text = "λ" * 4095 + "\0🧪" + "a" * 4095
    ref = reference(text)
    async with asyncio.TaskGroup() as group:
        for i in range(75):
            group.create_task(
                SQLiteArchive(path).save(
                    scope, [ArchiveEntry(text=text), ArchiveEntry(text=str(i))]
                )
            )
    archive = SQLiteArchive(path)
    for i in range(75):
        assert await archive.read(scope, reference(str(i))) == Page(str(i), None)
    assert await archive.read(scope, ref) == Page(text[:4096], 1)
    assert await archive.read(scope, ref, 1) == Page(text[4096:], None)
    assert await archive.read(scope, ref, -1) is None
    assert await archive.read(scope, ref, 2) is None
    assert await archive.read(scope, ref, 10**50) is None


async def test_scope_and_deletion(tmp_path: Path) -> None:
    archive = SQLiteArchive(tmp_path / "archive.db")
    ref = reference("same")
    owner = Scope("chat", "sam")
    anon = Scope("chat")
    for scope in (owner, anon):
        await archive.save(scope, [ArchiveEntry(text="same")])
    for other in (Scope("chat", "lee"), Scope("other", "sam"), Scope("chat", "")):
        assert await archive.read(other, ref) is None
    await archive.delete(owner)
    assert await archive.read(owner, ref) is None
    assert await archive.read(anon, ref) == Page("same", None)


async def test_invalid_batch_rolls_back_every_page(tmp_path: Path) -> None:
    archive = SQLiteArchive(tmp_path / "archive.db")
    scope = Scope("conversation")
    ref = reference("valid")
    await archive.save(scope, [])
    with closing(sqlite3.connect(archive.path)) as db, db:
        db.execute("""CREATE TRIGGER reject_entry BEFORE INSERT ON context_pages
                   WHEN NEW.body = 'invalid' BEGIN SELECT RAISE(ABORT, 'rejected'); END""")
    with pytest.raises(sqlite3.IntegrityError, match="rejected"):
        await archive.save(
            scope, [ArchiveEntry(text="valid"), ArchiveEntry(text="invalid")]
        )
    assert await archive.read(scope, ref) is None
