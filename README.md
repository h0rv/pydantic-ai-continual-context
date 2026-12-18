# Pydantic AI Continual Context

An independent experiment in keeping long conversations useful after repeated compaction.

The first question is whether an agent can recover an earlier decision, recognize when it changed, and continue the right task. The plan is to replay the same sessions with different compaction strategies and compare the results against Pydantic AI's defaults.

Only the package scaffold exists so far.

## Development

Use Python 3.15 and [uv](https://docs.astral.sh/uv/).

```sh
uv sync --locked
uv run ruff check
uv run ty check
uv build
```
