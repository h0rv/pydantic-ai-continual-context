import asyncio
from dataclasses import replace
from pathlib import Path

import pytest
import pytest_asyncio
from pydantic_ai.conversation import Conversation
from pydantic_ai.conversation_store import ConversationConflict
from pydantic_ai.messages import ModelRequest, UserPromptPart
from pydantic_ai_harness.conversation_store import SqliteConversationStore

from pydantic_ai_multiplayer import Permission, Post, SharedConversation

pytestmark = pytest.mark.asyncio


class Grants:
    def __init__(self) -> None:
        self.grants = {
            ("alex", "team", "topic"): Permission.WRITE,
            ("sam", "team", "topic"): Permission.READ,
        }

    async def permission(
        self, *, actor_id: str, scope: str, conversation_id: str
    ) -> Permission | None:
        return self.grants.get((actor_id, scope, conversation_id))


@pytest.fixture
def policy() -> Grants:
    return Grants()


@pytest_asyncio.fixture
async def room(tmp_path: Path, policy: Grants) -> SharedConversation:
    store = SqliteConversationStore(database=tmp_path / "shared.sqlite")
    original = Conversation(
        conversation_id="topic",
        messages=[ModelRequest(parts=[UserPromptPart("private")])],
    )
    await store.save(original, scope="team")
    return SharedConversation(
        store=store,
        policy=policy,
        actor_id="alex",
        scope="team",
        conversation_id="topic",
    )


async def test_people_share_posts_not_private_history(
    room: SharedConversation, policy: Grants
) -> None:
    sam = replace(room, actor_id="sam")
    start = await sam.read()
    assert not start.posts
    with pytest.raises(PermissionError):
        await sam.post("not allowed", expected_revision=start.revision)
    revision = await room.post("sam: hi", expected_revision=start.revision)
    assert (await sam.read()).posts == (Post("alex", "sam: hi"),)
    policy.grants["sam", "team", "topic"] = Permission.WRITE
    await sam.post("hello", expected_revision=revision)
    assert (await room.read()).posts == (Post("alex", "sam: hi"), Post("sam", "hello"))
    original = await room.store.load("topic", scope="team")
    assert original and len(original.messages) == 3
    policy.grants.clear()
    with pytest.raises(PermissionError):
        await sam.read()


async def test_scope_and_missing_room_are_not_disclosed(
    room: SharedConversation, policy: Grants
) -> None:
    policy.grants["alex", "other", "topic"] = Permission.WRITE
    policy.grants["alex", "team", "missing"] = Permission.WRITE
    revision = (await room.read()).revision
    for hidden in (
        replace(room, scope="other"),
        replace(room, conversation_id="missing"),
        replace(room, actor_id="outsider"),
    ):
        with pytest.raises(PermissionError, match="Conversation unavailable"):
            await hidden.read()
        with pytest.raises(PermissionError, match="Conversation unavailable"):
            await hidden.post("blocked", expected_revision=revision)
    assert await room.store.load("missing", scope="team") is None
    assert (await room.read()).revision == revision
    with pytest.raises(ValueError):
        replace(room, scope="")


async def test_changed_revision_never_overwrites(room: SharedConversation) -> None:
    start = await room.read()
    await room.post("first", expected_revision=start.revision)
    with pytest.raises(ConversationConflict):
        await room.post("second", expected_revision=start.revision)
    assert (await room.read()).posts == (Post("alex", "first"),)


async def test_concurrent_writers_cannot_both_save(
    room: SharedConversation, tmp_path: Path
) -> None:
    barrier = asyncio.Barrier(2)

    class RacingStore(SqliteConversationStore):
        async def load(
            self,
            conversation_id: str,
            *,
            limit: int | None = None,
            scope: str | None = None,
        ) -> Conversation | None:
            loaded = await super().load(conversation_id, limit=limit, scope=scope)
            # Both writers see the same revision before either saves.
            await barrier.wait()
            return loaded

    writer = replace(room, store=RacingStore(database=tmp_path / "shared.sqlite"))
    revision = (await room.read()).revision
    async with asyncio.timeout(10):
        results = await asyncio.gather(
            writer.post("one", expected_revision=revision),
            writer.post("two", expected_revision=revision),
            return_exceptions=True,
        )
    assert sum(isinstance(result, ConversationConflict) for result in results) == 1
    saved = await room.read()
    assert saved.revision in results
    assert len(saved.posts) == 1


async def test_pax_command(room: SharedConversation) -> None:
    pytest.importorskip("pydantic_ai_pax")
    from pydantic_ai_pax.commands import Commands

    from pydantic_ai_multiplayer.pax import shared_command

    registry = Commands()
    registry.register(shared_command(room))
    revision = (await room.read()).revision
    assert await registry.execute_async("/shared") == f"Revision: {revision}"
    assert "Usage:" in await registry.execute_async("/shared invalid")
    command = f"/shared {revision} it's me"
    assert (await registry.execute_async(command)).startswith("Posted.")
    assert "changed" in await registry.execute_async(command)
    assert "it's me" in await registry.execute_async("/shared")
    assert (await room.read()).posts == (Post("alex", "it's me"),)
