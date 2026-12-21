# Store tool output in PostgreSQL

Run `uv sync --extra postgres` in a checkout. To install it in another project, use:

```sh
uv add 'pydantic-ai-context-management[postgres] @ git+https://github.com/h0rv/pydantic-ai-bots.git#subdirectory=pkgs/context-management'
```

Your application owns the asyncpg pool. Keep it open while the agent can save or read results.

```python
import asyncpg

from pydantic_ai import Agent
from pydantic_ai_context_management import context_management
from pydantic_ai_context_management.postgres import PostgresArchive


async def configure(pool: asyncpg.Pool) -> Agent[None, str]:
    archive = PostgresArchive(pool)
    await archive.create_schema()
    return Agent(capabilities=[context_management(archive=archive)])
```

`create_schema()` creates the `context_pages` table in the current PostgreSQL schema. You can call it more than once. If you run it during deployment, the application role only needs schema usage and permission to select, insert and delete rows. Use the same trusted `search_path` on every connection. The archive does not create tables during reads or writes.

`await archive.save(scope, outputs)` accepts a `Sequence[ArchiveEntry]`. Each frozen Pydantic model computes its own `ref` from the SHA256 digest of its text. The whole batch commits together or rolls back. PostgreSQL serializes saves and deletes for the same scope with a transaction advisory lock. A repeated save leaves existing pages unchanged.

To use `PostgresArchive` directly, pass the same scope to both calls. This example assumes you have an open pool and have already created the table.

```python
from pydantic_ai_context_management.archive import ArchiveEntry, Scope
from pydantic_ai_context_management.postgres import PostgresArchive

archive = PostgresArchive(pool)
scope = Scope(conversation_id="reports", user_id="sam")
entry = ArchiveEntry(text="Report submitted")
await archive.save(scope, (entry,))
page = await archive.read(scope, entry.ref)
```

`await archive.read(scope, ref, page=0)` returns a `Page` or `None` if that exact page is missing. Pages contain up to 4,096 characters. The archive stores UTF8 bytes in `bytea` columns so it can preserve NUL characters. This is not encryption. Restrict database access and protect backups.

Authorize the user and conversation IDs in the application. An anonymous user and a user with an empty ID have separate archives. When you retire a conversation, stop its writers before calling `await archive.delete(scope)`. A later save can recreate deleted pages.

## Run the database tests

Set `CONTINUAL_CONTEXT_TEST_POSTGRES_DSN` to an asyncpg connection URL for a disposable test database. The test role needs permission to create schemas. Each test creates a separate schema and drops it when the test ends. Without this variable, the tests skip without connecting.

```sh
uv run --extra postgres pytest -q tests/test_postgres.py
```
