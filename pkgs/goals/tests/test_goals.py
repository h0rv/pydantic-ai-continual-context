from pathlib import Path

import pytest
from pydantic_ai import Agent, RunContext
from pydantic_ai.models.test import TestModel as OfflineModel
from pydantic_ai_harness.memory import (
    InMemoryMemoryStore,
    MemoryFile,
    SqliteMemoryStore,
)

from pydantic_ai_goals import GoalConflict, Goals

pytestmark = pytest.mark.asyncio


async def accept(ctx: RunContext[None], output: object) -> None:
    return None


async def test_restart_and_stale_snapshot(tmp_path: Path) -> None:
    db = tmp_path / "goals.db"
    first = Goals(SqliteMemoryStore(database=db), scope="team")
    goal = await first.create("Publish the report")
    original = await first.update_progress(goal, "Draft ready")
    paused = await first.pause(original)
    second = Goals(SqliteMemoryStore(database=db), scope="team")
    loaded = await second.get(goal.id)
    assert loaded == paused
    with pytest.raises(GoalConflict):
        await second.for_run(loaded, verify=accept)
    resumed = await second.resume(loaded)
    assert resumed.id == goal.id
    assert resumed.progress == "Draft ready"
    with pytest.raises(GoalConflict):
        await first.complete(original)
    assert await first.get(goal.id) == resumed


async def test_concurrent_cancel_wins_between_read_and_write(tmp_path: Path) -> None:
    db = tmp_path / "goals.db"
    owner = Goals(SqliteMemoryStore(database=db), scope="team")
    goal = await owner.create("Publish")

    class InterleavedStore(SqliteMemoryStore):
        async def read(self, path: str, *, max_chars: int) -> MemoryFile | None:
            snapshot = await super().read(path, max_chars=max_chars)
            await owner.cancel(goal)
            return snapshot

    worker = Goals(InterleavedStore(database=db), scope="team")
    with pytest.raises(GoalConflict, match="during write"):
        await worker.complete(goal)
    assert (await owner.get(goal.id)).status == "cancelled"


async def test_scope() -> None:
    store = InMemoryMemoryStore()
    owner = Goals(store, scope="one/../two")
    other = Goals(store, scope="two")
    goal = await owner.create("private")
    with pytest.raises(KeyError):
        await other.get(goal.id)
    with pytest.raises(KeyError):
        await other.cancel(goal)
    with pytest.raises(KeyError):
        await other.for_run(goal, verify=accept)
    assert await owner.get(goal.id) == goal


@pytest.mark.parametrize("paused", [False, True])
async def test_cancel_is_final(paused: bool) -> None:
    goals = Goals(InMemoryMemoryStore(), scope="team")
    goal = await goals.create("Publish")
    cancelled = await goals.cancel(await goals.pause(goal) if paused else goal)
    assert cancelled.status == "cancelled"
    for operation in (goals.pause, goals.resume, goals.complete, goals.cancel):
        with pytest.raises(GoalConflict):
            await operation(cancelled)
    with pytest.raises(GoalConflict):
        await goals.update_progress(goal, "late result")
    assert await goals.get(goal.id) == cancelled


async def test_harness_retries_and_leaves_completion_to_host() -> None:
    goals = Goals(InMemoryMemoryStore(), scope="team")
    goal = await goals.update_progress(await goals.create("Publish"), "Reviewed")
    outputs: list[object] = []

    async def verify(ctx: RunContext[None], output: object) -> str | None:
        outputs.append(output)
        return "Missing receipt" if len(outputs) == 1 else None

    agent = Agent[None, str](OfflineModel(call_tools=[], custom_output_text="ready"))
    capability = await goals.for_run(goal, verify=verify)
    assert "Reviewed" in capability.get_instructions()
    await agent.run("Continue", capabilities=[capability])
    assert outputs == ["ready", "ready"]
    assert await goals.get(goal.id) == goal
    completed = await goals.complete(goal)
    assert completed.status == "completed"
    with pytest.raises(GoalConflict):
        await goals.resume(completed)


async def test_cancel_during_verification() -> None:
    goals = Goals(InMemoryMemoryStore(), scope="team")
    goal = await goals.create("Publish")

    async def verify(ctx: RunContext[None], output: object) -> None:
        await goals.cancel(goal)

    agent = Agent[None, str](OfflineModel(call_tools=[]))
    capability = await goals.for_run(goal, verify=verify)
    with pytest.raises(GoalConflict):
        await agent.run("Continue", capabilities=[capability])
    assert (await goals.get(goal.id)).status == "cancelled"
