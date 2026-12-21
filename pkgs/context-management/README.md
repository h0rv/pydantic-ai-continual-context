# Pydantic AI Context Management

This Pydantic AI Harness capability lets agents retrieve earlier tool results without repeating an action. For example, an agent can look up a receipt without submitting the report again.

By default, the capability saves older results in SQLite and replaces them with references. The agent can call `context_read` to retrieve the original text. Compaction requires no extra model calls in this mode.

## Use with Pydantic AI

Install from GitHub with Python 3.11 or newer.

```sh
uv add 'git+https://github.com/h0rv/pydantic-ai-bots.git#subdirectory=pkgs/context-management'
```

Add one capability to your agent.

```python
from pathlib import Path

from pydantic_ai import Agent
from pydantic_ai_context_management import context_management

agent = Agent(
    name="reports",
    capabilities=[context_management(archive=Path.home() / "reports.sqlite3")],
)
```

Supply your model and tools as usual. Save the conversation separately. Reuse the same `conversation_id` and `user_id` when you resume it, or the references will not resolve.

## Use with Pax

From `pkgs/context-management`, run `uv run --extra pax pax`. Enter these commands in Pax:

```text
/plugins disable compaction
/plugins add context_management pydantic_ai_context_management.pax
/plugins configure context_management
```

The plugin works in ordinary sessions. The web orchestrator still uses its own sliding window. See [Pax setup and removal](docs/pax.md).

## Choose a strategy

Pass `strategy` to `context_management`. Start with `recoverable` if tool results take up most of your context.

| Strategy | What the agent keeps |
| --- | --- |
| `recoverable` (default) | The dialogue and tool calls stay intact. The agent keeps the last three results and can retrieve older ones. |
| [`transparent`](docs/transparent.md) | The agent keeps the exact dialogue but replaces older tool exchanges with short descriptions and references. |
| [`lcm`](docs/lcm.md) | The agent keeps recent turns and summaries it can expand to read the original text. You must supply a `summary_model`. |
| `native` | The Harness keeps a sliding window and discards older history without archiving it. Use this for comparison. |

Compaction starts at `threshold_tokens` (32,000 by default). This is a trigger, not a hard limit. Use the [replay tool](docs/replay.md) to compare strategies on the same conversation before you switch.

## Storage and privacy

Pass a `Path` for SQLite. See the setup guides for [local files and cloud storage](docs/objects.md) and [PostgreSQL](docs/postgres.md). Keep the archive private and outside the agent's workspace. Your application must authorize access to each conversation. The library does not redact or encrypt the text.

## Design references

[LCM: Lossless Context Management](https://arxiv.org/abs/2605.04050) describes how to link summaries to the original messages. Our `lcm` strategy uses that approach. [lossless-claw](https://github.com/Martian-Engineering/lossless-claw) implements it for OpenClaw.

[Wait... what was I doing?](https://arxiv.org/abs/2611.38421) compares compaction methods in Pi. We adapted its approach to keeping dialogue intact for `transparent`.

[Useful Memories Become Faulty When Continuously Updated by LLMs](https://arxiv.org/abs/2605.12978) reports that repeated rewrites can make memory less useful. We keep the original text so the agent can check a summary against its source.

## Development

Run these commands from `pkgs/context-management`.

```sh
uv sync --locked --all-extras
uv run --no-sync pytest -q
uv run --no-sync ruff check
uv run --no-sync ruff format --check
uv run --no-sync ty check
uv build
```

Set `CONTINUAL_CONTEXT_TEST_POSTGRES_DSN` to run the database tests against a disposable PostgreSQL database. Cloud tests use SDK stubs. Tests need no model credentials.
