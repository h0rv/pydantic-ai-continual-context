# Pydantic AI Continual Context

Recover old tool output without running the tool again. If an agent submitted a report and later needs the receipt, it can read the original response instead of submitting the report twice.

`RecoverableToolResults` is an experimental Pydantic AI capability. It uses the Harness `ClearToolResults` strategy to select old results, saves the text in SQLite, and puts a `context_read` reference in place of each result. It needs no summarization model.

## Use it

```python
from pathlib import Path

from pydantic_ai import Agent
from pydantic_ai.capabilities import CompactionThreshold
from pydantic_ai_continual_context import RecoverableToolResults, SQLiteArchive

archive = SQLiteArchive(Path.home() / "context.sqlite3")
agent = Agent(
    name="reports",
    capabilities=[
        CompactionThreshold(tokens=32_000),
        RecoverableToolResults(archive=archive, keep_pairs=3, min_clear_tokens=1024),
    ],
)
```

Add your tools and pass a model when you run the agent. The threshold controls when Pydantic AI requests compaction. The capability keeps the last three tool pairs and skips compaction unless it would reclaim at least 1,024 estimated tokens. You can also call `await agent.compact_history(history, conversation_id=...)` explicitly.

The agent can call `context_read(ref, page=0)` to retrieve up to 4,096 characters at a time. The result includes `next_page`. The tool returns `null` for missing pages. Old reads can be cleared again without creating copies of the archive.

## State and limits

* Your application still saves and restores conversation history. Keep the same `user_id` and `conversation_id` on resume. The application must authorize these IDs. A fork with a new ID cannot read the original conversation's archive.
* SQLite stores the text available at compaction time, including JSON rendered by Pydantic AI. It cannot recover data that another capability already truncated. Tools with files in the current history are skipped. Use `exclude_tools` to keep specific tools out of the archive.
* Archive writes commit before the capability returns references. If saving fails, compaction raises. An abandoned model attempt can leave unused entries. Identical text in the same scope shares a reference.
* The database is plaintext. Use a private directory outside the agent's workspace. When retiring a conversation, stop its writers and call `await archive.delete(Scope(conversation_id, user_id))` with `Scope` imported from this package.
* This does not summarize prose or guarantee the entire conversation fits the model window. It is a baseline for evaluating other compaction strategies.

## Verify locally

Use Python 3.15 and [uv](https://docs.astral.sh/uv/). Tests run offline with Pydantic AI's `FunctionModel` and `TestModel`.

```sh
uv sync --locked
uv run pytest -q
uv run ruff check
uv run ty check
uv build
```

[The recovery test](tests/test_capability.py) serializes compacted history, opens a fresh agent, and has a scripted model recover a receipt through the registered tool. It tests the recovery path, not whether a live model will choose to use it.
