# Pydantic AI Continual Context

Keep earlier evidence available when a conversation outgrows the model window. If an agent submitted a report and later needs the receipt, it can read the archived response instead of submitting the report again.

This is an independent, experimental library for Pydantic AI and Pax. The default strategy uses SQLite and makes no extra model calls.

## Pydantic AI

From a project using Python 3.15, install the local checkout with `uv add /path/to/pydantic-ai-continual-context`. Add one capability to your agent:

```python
from pathlib import Path

from pydantic_ai import Agent
from pydantic_ai_continual_context import continual_context

agent = Agent(
    name="reports",
    capabilities=[continual_context(archive=Path.home() / "reports.sqlite3")],
)
```

Supply your model and tools as usual. Save the conversation with Pydantic AI and retain its `conversation_id` and `user_id` when resuming. The archive stores removed text, not the active session.

## Choose a strategy

| `strategy` | What stays in context | What can be recovered |
| --- | --- | --- |
| `recoverable` (default) | Dialogue, calls, the last three results and references for older results | Earlier tool output through `context_read` |
| [`transparent`](docs/transparent.md) | Dialogue in its original roles, recent turns and short descriptions of old calls | Tool output and long arguments through `context_read` |
| [`lcm`](docs/lcm.md) | Recent turns and a hierarchy of summaries | Source transcripts through `context_expand`, `context_search` and `context_read` |
| `native` | The Harness sliding window targeting half the threshold | No archive. This is a comparison baseline, not provider compaction. |

`threshold_tokens` defaults to 32,000. It requests compaction but does not guarantee the result fits the model window. `keep_turns` protects completed turns in addition to the current one. Use a consistent strategy for a conversation. Switching can make older references unavailable.

```python
from pathlib import Path

from pydantic_ai_continual_context import CompactionTuning

settings = CompactionTuning(threshold_tokens=24_000, keep_turns=2, fanout=4)
context = settings.build(
    archive=Path.home() / "reports.sqlite3",
    strategy="lcm",
    summary_model="openai:gpt-5-mini",
)
```

Pass `context` in `Agent(capabilities=[context])`. LCM requires a configured provider and sends earlier conversation content to the summary model. Summaries can be wrong. Check original evidence before acting.

## Pax

From this checkout, run `uv run --extra pax pax`. In Pax:

```text
/plugins disable compaction
/plugins add continual_context pydantic_ai_continual_context.pax
/plugins configure continual_context
```

This affects ordinary sessions. The web orchestrator uses its own sliding window. [Pax setup, limitations and removal](docs/pax.md).

## Storage

Pass a `Path` for SQLite or supply an archive instance. [Local files, S3 and GCS](docs/objects.md) use immutable files or objects. [PostgreSQL](docs/postgres.md) uses an application owned pool. Install only the extras you need: `postgres`, `s3`, `gcs` or `pax`.

* The application must authorize conversation and user IDs. References are hashes, not credentials. A fork with a new ID cannot read the original archive.
* Keep the archive private, outside the agent workspace. Text is not redacted or encrypted by this library. The archive cannot restore earlier truncation or hidden reasoning.
* Writes finish before a compaction returns references. An abandoned attempt can leave unused entries. Once all writers have stopped, remove a conversation with `await archive.delete(Scope(conversation_id, user_id))`.

## Evaluate

```sh
uv run python -m pydantic_ai_continual_context.replay
uv run python -m pydantic_ai_continual_context.replay --history messages.json --probe 'cancel release'
```

The default replay compares four strategies on the same 12 synthetic turns, including a reversed decision. It checks whether evidence is inline, reachable through a reference, or missing. This is not a model accuracy score. [Replay exports, tune parameters, or run an optional live continuation](docs/replay.md).

## Development

```sh
uv sync --locked --all-extras
uv run --no-sync pytest -q
uv run --no-sync ruff check
uv run --no-sync ruff format --check
uv run --no-sync ty check
uv build
```

PostgreSQL tests require `CONTINUAL_CONTEXT_TEST_POSTGRES_DSN` pointing to a disposable database. Cloud tests use SDK stubs. Tests do not require model credentials.
