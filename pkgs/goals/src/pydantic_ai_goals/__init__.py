"""Persistent objectives with run-specific Harness verification."""

from dataclasses import dataclass
from hashlib import sha256
from typing import Literal, TypeVar
from uuid import UUID, uuid4

from pydantic import BaseModel, Field
from pydantic_ai import RunContext
from pydantic_ai_harness.goal import Goal, GoalVerifier
from pydantic_ai_harness.memory import MemoryConflictError, MemoryStore

__all__ = ["GoalConflict", "GoalRecord", "GoalStatus", "Goals"]

GoalStatus = Literal["active", "paused", "cancelled", "completed"]
_Deps = TypeVar("_Deps")
_MAX_CHARS = 65_536


class GoalConflict(RuntimeError):
    """The snapshot is stale or the goal does not allow this operation."""


class GoalRecord(BaseModel, frozen=True, strict=True, extra="forbid"):
    """An immutable snapshot. Use the returned snapshot after each change."""

    id: UUID = Field(default_factory=uuid4)
    objective: str = Field(pattern=r"\S")
    progress: str = ""
    status: GoalStatus = "active"
    revision: int = Field(default=1, ge=1)


@dataclass(frozen=True)
class Goals:
    """Manage goals within one application-selected scope."""

    store: MemoryStore
    scope: str

    def __post_init__(self) -> None:
        if not self.scope.strip():
            raise ValueError("scope must not be blank")

    def _path(self, goal_id: UUID) -> str:
        namespace = sha256(self.scope.encode()).hexdigest()
        return f"goals/{namespace}/{goal_id.hex}.json"

    async def _save(self, goal: GoalRecord, version: str | None) -> GoalRecord:
        data = goal.model_dump_json()
        if len(data) > _MAX_CHARS:
            raise ValueError("goal record exceeds 65536 characters")
        try:
            await self.store.write(self._path(goal.id), data, expected_version=version)
        except MemoryConflictError as exc:
            raise GoalConflict("goal changed during write") from exc
        return goal

    async def create(self, objective: str) -> GoalRecord:
        return await self._save(GoalRecord(objective=objective), None)

    async def _load(self, goal_id: UUID) -> tuple[GoalRecord, str]:
        file = await self.store.read(self._path(goal_id), max_chars=_MAX_CHARS)
        if file is None:
            raise KeyError(goal_id)
        if file.truncated:
            raise ValueError("truncated goal record")
        goal = GoalRecord.model_validate_json(file.content, strict=True)
        if goal.id != goal_id:
            raise ValueError("mismatched goal ID")
        return goal, file.version

    async def get(self, goal_id: UUID) -> GoalRecord:
        """Raise KeyError if this scope has no such goal."""
        goal, _ = await self._load(goal_id)
        return goal

    async def _check(self, goal: GoalRecord, *allowed: GoalStatus) -> str:
        current, version = await self._load(goal.id)
        if current != goal:
            raise GoalConflict("stale goal snapshot")
        if current.status not in allowed:
            raise GoalConflict(f"operation not allowed on {current.status} goal")
        return version

    async def _change(
        self,
        goal: GoalRecord,
        status: GoalStatus,
        *allowed: GoalStatus,
        progress: str | None = None,
    ) -> GoalRecord:
        version = await self._check(goal, *allowed)
        updated = GoalRecord(
            id=goal.id,
            objective=goal.objective,
            progress=goal.progress if progress is None else progress,
            status=status,
            revision=goal.revision + 1,
        )
        return await self._save(updated, version)

    async def update_progress(self, goal: GoalRecord, progress: str) -> GoalRecord:
        return await self._change(goal, "active", "active", progress=progress)

    async def pause(self, goal: GoalRecord) -> GoalRecord:
        return await self._change(goal, "paused", "active")

    async def resume(self, goal: GoalRecord) -> GoalRecord:
        return await self._change(goal, "active", "paused")

    async def cancel(self, goal: GoalRecord) -> GoalRecord:
        return await self._change(goal, "cancelled", "active", "paused")

    async def complete(self, goal: GoalRecord) -> GoalRecord:
        return await self._change(goal, "completed", "active")

    async def for_run(
        self, goal: GoalRecord, *, verify: GoalVerifier[_Deps]
    ) -> Goal[_Deps]:
        """Build a fresh capability without committing completion on the run's behalf."""
        await self._check(goal, "active")

        async def check(ctx: RunContext[_Deps], output: object) -> str | None:
            await self._check(goal, "active")
            gap = await verify(ctx, output)
            await self._check(goal, "active")
            return gap

        text = goal.objective
        if goal.progress:
            text += f"\n\nProgress so far:\n{goal.progress}"
        return Goal(goal=text, id=f"goal_{goal.id.hex}", verify=check)
