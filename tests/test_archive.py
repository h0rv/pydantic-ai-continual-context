import asyncio
from pathlib import Path

import pytest

from pydantic_ai_continual_context import Page, Scope, SQLiteArchive
from pydantic_ai_continual_context.archive import reference

pytestmark = pytest.mark.asyncio


async def test_concurrent_replay_and_paging(tmp_path: Path) -> None:
    path = tmp_path / "archive.db"
    scope = Scope("conversation")
    text = "λ" * 4095 + "\0🧪" + "a" * 4095
    ref = reference(text)
    async with asyncio.TaskGroup() as group:
        for i in range(75):
            group.create_task(
                SQLiteArchive(path).save(scope, {ref: text, reference(str(i)): str(i)})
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
        await archive.save(scope, {ref: "same"})
    for other in (Scope("chat", "lee"), Scope("other", "sam"), Scope("chat", "")):
        assert await archive.read(other, ref) is None
    await archive.delete(owner)
    assert await archive.read(owner, ref) is None
    assert await archive.read(anon, ref) == Page("same", None)


async def test_invalid_batch_rolls_back_every_page(tmp_path: Path) -> None:
    archive = SQLiteArchive(tmp_path / "archive.db")
    scope = Scope("conversation")
    ref = reference("valid")
    with pytest.raises(ValueError, match="reference"):
        await archive.save(scope, {ref: "valid", "wrong": "invalid"})
    assert await archive.read(scope, ref) is None
