# Pydantic AI Bots

Three independent Python libraries for agents that work across sessions. You can use any one of them without Pax. This repository does not run a bot service or schedule work.

| Library | When to use it | Storage |
| --- | --- | --- |
| [Context management](pkgs/context-management/) | Let an agent recover an earlier result without repeating the action. | `Archive` supports SQLite, PostgreSQL, local files, S3 and GCS. |
| [Multiplayer](pkgs/multiplayer/) | Let several people contribute attributed messages to a conversation. Reject replies based on an outdated revision. | Supply a Pydantic AI `ConversationStore` and your application's `AccessPolicy`. |
| [Goals](pkgs/goals/) | Keep an objective across runs. Pause it, cancel it or verify a run against it with Harness `Goal`. | Supply a dedicated Harness `MemoryStore` with version checks. |

Start with the [Harness and Pax catalog](docs/catalog.md) to see what you can use directly. For example, `WorkLog` may be enough if you only want to look up earlier tool results. Use `Planning` if all you need is a saved checklist.

## Install one library

Use Python 3.11 or newer. Choose the package directory in the Git URL.

```sh
uv add 'git+https://github.com/h0rv/pydantic-ai-bots.git#subdirectory=pkgs/goals'
```

```python
from pydantic_ai_harness.memory import SqliteMemoryStore
from pydantic_ai_goals import Goals

goals = Goals(SqliteMemoryStore(database="goals.db"), scope="reports")
```

See the [handoff test](tests/test_handoff.py) for a complete example. A reviewer can ask for confirmation without seeing a private receipt. The application checks the receipt and records completion. A worker with an outdated copy of the goal cannot reopen it after a restart.

## Pax

The [context plugin](pkgs/context-management/docs/pax.md) works in ordinary Pax sessions. The web orchestrator still uses its own compaction settings. A host can register the [multiplayer command](pkgs/multiplayer/#pax) for one authenticated person. Sharing posts does not grant access to a terminal or archived tool results.

## Development

Each directory under `pkgs/` is a standalone uv project with its own `pyproject.toml`, environment and lockfile. The root project has a separate shared lock for testing the three local libraries together. It does not publish a combined package.

```sh
# Run the integration test from the repository root.
uv run --locked pytest -q

# Check a library in isolation.
cd pkgs/context-management
uv sync --locked --all-extras
uv run --no-sync pytest -q
uv run --no-sync ruff check
uv run --no-sync ruff format --check
uv run --no-sync ty check
uv build
```

After changing a library's dependencies, run `uv lock` in that library and again at the root. CI tests each project separately on Python 3.11 through 3.15. The [replay guide](pkgs/context-management/docs/replay.md) explains how to compare compaction strategies offline.

## Moving from continual context

Replace `pydantic_ai_continual_context.continual_context` with `pydantic_ai_context_management.context_management`. Reinstall from `pkgs/context-management` rather than the repository root. Existing archive keys and storage paths are unchanged. Pax users should follow the [plugin migration steps](pkgs/context-management/docs/pax.md).
