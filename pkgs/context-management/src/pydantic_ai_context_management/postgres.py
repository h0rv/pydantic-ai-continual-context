"""PostgreSQL storage for immutable tool output."""

from __future__ import annotations

import json
from collections.abc import AsyncGenerator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from hashlib import sha256

import asyncpg

from pydantic_ai_context_management.archive import PAGE_SIZE, ArchiveEntry, Page, Scope


def _key(scope: Scope) -> bytes:
    # Keep the index key bounded even for long IDs. JSON distinguishes null and "".
    ids = json.dumps((scope.user_id, scope.conversation_id), ensure_ascii=False)
    return sha256(ids.encode()).digest()


@dataclass(frozen=True, slots=True)
class PostgresArchive:
    """Use a caller-owned pool. Call create_schema before the first use."""

    pool: asyncpg.Pool

    async def create_schema(self) -> None:
        """Create the table in the pool's current schema if it does not exist."""
        async with self.pool.acquire() as conn, conn.transaction():
            # IF NOT EXISTS alone can race on PostgreSQL's catalog indexes.
            await conn.execute(
                "SELECT pg_advisory_xact_lock(hashtext('context_pages'), 0)"
            )
            await conn.execute("""CREATE TABLE IF NOT EXISTS context_pages (
                scope BYTEA NOT NULL, ref BYTEA NOT NULL, page BIGINT NOT NULL,
                body BYTEA NOT NULL, has_next BOOLEAN NOT NULL,
                PRIMARY KEY (scope, ref, page)
            )""")

    @asynccontextmanager
    async def _write(
        self, key: bytes
    ) -> AsyncGenerator[asyncpg.pool.PoolConnectionProxy]:
        async with (
            self.pool.acquire() as conn,
            conn.transaction(isolation="read_committed"),
        ):
            # Serialize overlapping batches and deletes, even across processes.
            # Only the lock uses a prefix. Queries always use the full digest.
            await conn.execute(
                "SELECT pg_advisory_xact_lock($1::bigint)",
                int.from_bytes(key[:8], signed=True),
            )
            yield conn

    async def save(self, scope: Scope, outputs: Sequence[ArchiveEntry]) -> None:
        key = _key(scope)
        async with self._write(key) as conn:
            for entry in outputs:
                ref = entry.ref.encode()
                text = entry.text
                await conn.executemany(
                    """INSERT INTO context_pages (scope, ref, page, body, has_next)
                       VALUES ($1, $2, $3, $4, $5) ON CONFLICT DO NOTHING""",
                    (
                        (
                            key,
                            ref,
                            start // PAGE_SIZE,
                            text[start : start + PAGE_SIZE].encode(),
                            start + PAGE_SIZE < len(text),
                        )
                        for start in range(0, max(1, len(text)), PAGE_SIZE)
                    ),
                )

    async def read(self, scope: Scope, ref: str, page: int = 0) -> Page | None:
        if not 0 <= page < 2**63:
            return None
        row = await self.pool.fetchrow(
            """SELECT body, has_next FROM context_pages
               WHERE scope = $1 AND ref = $2 AND page = $3""",
            _key(scope),
            ref.encode(),
            page,
        )
        if row is None:
            return None
        return Page(
            text=row["body"].decode(), next_page=page + 1 if row["has_next"] else None
        )

    async def delete(self, scope: Scope) -> None:
        """Remove all pages for this user and conversation only."""
        key = _key(scope)
        async with self._write(key) as conn:
            await conn.execute("DELETE FROM context_pages WHERE scope = $1", key)
