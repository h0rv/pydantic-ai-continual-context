from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncGenerator
from typing import TYPE_CHECKING
from uuid import uuid4

import pytest
import pytest_asyncio

from pydantic_ai_context_management.archive import PAGE_SIZE, ArchiveEntry, Page, Scope

if TYPE_CHECKING:
    from pydantic_ai_context_management.postgres import PostgresArchive

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def archive() -> AsyncGenerator[PostgresArchive]:
    dsn = os.getenv("CONTINUAL_CONTEXT_TEST_POSTGRES_DSN")
    if not dsn:
        pytest.skip("Set CONTINUAL_CONTEXT_TEST_POSTGRES_DSN to a disposable database")
    import asyncpg

    from pydantic_ai_context_management.postgres import PostgresArchive

    # Only a generated identifier goes into DDL. Never use the default schema.
    schema = f"archive_test_{uuid4().hex}"
    async with asyncpg.create_pool(
        dsn, min_size=1, max_size=5, server_settings={"search_path": schema}
    ) as pool:
        await pool.execute(f"CREATE SCHEMA {schema}")
        try:
            archive = PostgresArchive(pool)
            await archive.create_schema()
            yield archive
        finally:
            await pool.execute(f"DROP SCHEMA {schema} CASCADE")


async def test_exact_pages_and_repeated_setup(archive: PostgresArchive) -> None:
    scope = Scope(conversation_id="chat\0'", user_id="名\0")
    first = "λ" * (PAGE_SIZE - 1) + "\0"
    second = "𝄞" * PAGE_SIZE
    entry = ArchiveEntry(text=first + second)
    empty = ArchiveEntry(text="")
    await archive.save(scope, (entry, empty))
    await archive.create_schema()
    assert await archive.read(scope, empty.ref) == Page(text="", next_page=None)
    assert await archive.read(scope, entry.ref) == Page(text=first, next_page=1)
    last = Page(text=second, next_page=None)
    assert await archive.read(scope, entry.ref, 1) == last
    for page in (-1, 2, 2**63 - 1, 2**63):
        assert await archive.read(scope, entry.ref, page) is None
    assert await archive.read(scope, "' OR true --\0") is None
    await archive.pool.execute("DELETE FROM context_pages WHERE page = 0")
    assert await archive.read(scope, entry.ref) is None
    assert await archive.read(scope, entry.ref, 1) == last


async def test_scoped_deletion(archive: PostgresArchive) -> None:
    owner = Scope(conversation_id="chat")
    others = (
        Scope(conversation_id="chat", user_id=""),
        Scope(conversation_id="chat", user_id="anonymous"),
        Scope(conversation_id="other"),
    )
    entry = ArchiveEntry(text="same")
    await archive.save(owner, (entry,))
    for other in others:
        assert await archive.read(other, entry.ref) is None
        await archive.save(other, (entry,))
    await archive.delete(owner)
    await archive.delete(owner)
    assert await archive.read(owner, entry.ref) is None
    for other in others:
        assert await archive.read(other, entry.ref) == Page(text="same", next_page=None)


async def test_batch_rollback(archive: PostgresArchive) -> None:
    from asyncpg.exceptions import CheckViolationError

    scope = Scope(conversation_id="chat")
    first = ArchiveEntry(text="saved before the failure")
    second = ArchiveEntry(text="x" * (PAGE_SIZE + 1))
    await archive.pool.execute(
        "ALTER TABLE context_pages ADD CONSTRAINT fail_second_page CHECK (page = 0)"
    )
    with pytest.raises(CheckViolationError, match="fail_second_page"):
        await archive.save(scope, (first, second))
    assert await archive.read(scope, first.ref) is None
    assert await archive.read(scope, second.ref) is None
    assert await archive.read(scope, second.ref, 1) is None


async def test_concurrent_overlapping_batches(archive: PostgresArchive) -> None:
    scope = Scope(conversation_id="chat")
    shared = (ArchiveEntry(text="one"), ArchiveEntry(text="two"))
    unique = tuple(ArchiveEntry(text=str(i)) for i in range(20))
    async with asyncio.timeout(15), asyncio.TaskGroup() as group:
        for i, entry in enumerate(unique):
            batch = shared if i % 2 else shared[::-1]
            group.create_task(archive.save(scope, (*batch, entry)))
    for entry in (*shared, *unique):
        expected = Page(text=entry.text, next_page=None)
        assert await archive.read(scope, entry.ref) == expected
