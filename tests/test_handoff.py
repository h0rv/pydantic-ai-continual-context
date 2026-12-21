"""Exercise the three public packages together without Pax or a model provider."""

from dataclasses import replace
from pathlib import Path

import pytest
from pydantic_ai import Agent, RunContext
from pydantic_ai.conversation import Conversation
from pydantic_ai.messages import (
    ModelRequest,
    ModelResponse,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
)
from pydantic_ai.models.test import TestModel as OfflineModel
from pydantic_ai_context_management import (
    ArchiveEntry,
    Scope,
    SQLiteArchive,
    context_management,
)
from pydantic_ai_goals import GoalConflict, Goals
from pydantic_ai_harness.conversation_store import SqliteConversationStore
from pydantic_ai_harness.memory import SqliteMemoryStore
from pydantic_ai_multiplayer import Permission, Post, SharedConversation


class ReviewPolicy:
    async def permission(
        self, *, actor_id: str, scope: str, conversation_id: str
    ) -> Permission | None:
        if (scope, conversation_id) != ("billing", "report"):
            return None
        return Permission.WRITE if actor_id == "reviewer" else None


@pytest.mark.asyncio
async def test_review_does_not_grant_access_to_private_evidence(tmp_path: Path) -> None:
    goals = Goals(SqliteMemoryStore(database=tmp_path / "goals.db"), scope="billing")
    goal = await goals.create("Check that the report was submitted once.")
    archive = SQLiteArchive(tmp_path / "evidence.db")
    receipt = ArchiveEntry(text="Private receipt 42\n" + "details\n" * 500)
    agent = Agent[None, str](
        OfflineModel(call_tools=[], custom_output_text="Submitted."),
        capabilities=[
            context_management(archive=archive, keep_pairs=0, min_clear_tokens=1)
        ],
    )
    compacted = await agent.compact_history(
        [
            ModelRequest.user_text_prompt("Submit the report."),
            ModelResponse(parts=[ToolCallPart("submit", {}, "call")]),
            ModelRequest(parts=[ToolReturnPart("submit", receipt.text, "call")]),
            ModelResponse(parts=[TextPart("Submitted.")]),
            ModelRequest.user_text_prompt("Check the receipt."),
        ],
        conversation_id="report",
        user_id="owner",
    )
    store = SqliteConversationStore(database=tmp_path / "chat.db")
    await store.save(
        Conversation(conversation_id="report", messages=compacted.all_messages()),
        scope="billing",
    )
    reviewer = SharedConversation(
        store=store,
        policy=ReviewPolicy(),
        scope="billing",
        conversation_id="report",
        actor_id="reviewer",
    )
    before = await reviewer.read()
    assert not before.posts
    await reviewer.post("Please confirm.", expected_revision=before.revision)
    assert (await reviewer.read()).posts == (Post("reviewer", "Please confirm."),)
    with pytest.raises(PermissionError):
        await replace(reviewer, actor_id="stranger").read()
    assert await archive.read(Scope("report", "reviewer"), receipt.ref) is None

    async def verify(ctx: RunContext[None], output: object) -> str | None:
        page = await archive.read(Scope("report", ctx.user_id), receipt.ref)
        return (
            None
            if page and page.text.startswith("Private receipt 42")
            else "Missing receipt"
        )

    saved = await store.load("report", scope="billing")
    assert saved is not None
    capability = await goals.for_run(goal, verify=verify)
    await agent.run(
        None,
        message_history=saved.messages,
        conversation_id="report",
        user_id="owner",
        capabilities=[capability],
    )
    await goals.complete(goal)
    restarted = Goals(
        SqliteMemoryStore(database=tmp_path / "goals.db"), scope="billing"
    )
    assert (await restarted.get(goal.id)).status == "completed"
    with pytest.raises(GoalConflict):
        await restarted.for_run(goal, verify=verify)
