"""Scoped, attributed human posts in a Pydantic AI conversation."""

from dataclasses import dataclass
from enum import Enum
from typing import Protocol

from pydantic_ai.conversation import Conversation
from pydantic_ai.conversation_store import ConversationConflict, ConversationStore
from pydantic_ai.messages import ModelRequest, UserPromptPart

__all__ = ["AccessPolicy", "Permission", "Post", "SharedConversation", "Snapshot"]

_ACTOR = "pydantic_ai_multiplayer.actor_id"


class Permission(Enum):
    READ = "read"
    WRITE = "write"  # Includes read access.


class AccessPolicy(Protocol):
    async def permission(
        self, *, actor_id: str, scope: str, conversation_id: str
    ) -> Permission | None:
        """Return the current grant, or None to deny access."""
        ...


@dataclass(frozen=True)
class Post:
    actor_id: str
    text: str


@dataclass(frozen=True)
class Snapshot:
    revision: str
    posts: tuple[Post, ...]


@dataclass(frozen=True, kw_only=True)
class SharedConversation:
    """Bind one authenticated person to one existing conversation on the server."""

    store: ConversationStore
    policy: AccessPolicy
    scope: str
    conversation_id: str
    actor_id: str

    def __post_init__(self) -> None:
        for value in (self.scope, self.conversation_id, self.actor_id):
            if not isinstance(value, str) or not value.strip():
                raise ValueError(
                    "Scope, conversation ID and actor ID must be nonempty."
                )

    async def _load(self, required: Permission) -> Conversation:
        grant = await self.policy.permission(
            actor_id=self.actor_id,
            scope=self.scope,
            conversation_id=self.conversation_id,
        )
        if grant is required or grant is Permission.WRITE:
            conversation = await self.store.load(
                self.conversation_id,
                scope=self.scope,
                limit=0 if required is Permission.WRITE else None,
            )
            if conversation is not None:
                return conversation
        raise PermissionError("Conversation unavailable.")

    async def read(self) -> Snapshot:
        """Return only attributed human posts, not tools, instructions or other history."""
        conversation = await self._load(Permission.READ)
        posts: list[Post] = []
        for message in conversation.messages:
            if not isinstance(message, ModelRequest) or not message.metadata:
                continue
            actor = message.metadata.get(_ACTOR)
            if isinstance(actor, str) and len(message.parts) == 1:
                part = message.parts[0]
                if isinstance(part, UserPromptPart) and isinstance(part.content, str):
                    posts.append(Post(actor, part.content))
        assert conversation.revision is not None
        return Snapshot(conversation.revision, tuple(posts))

    async def post(self, text: str, *, expected_revision: str) -> str:
        """Append plain text once. Return the new revision or raise ConversationConflict."""
        if not isinstance(text, str) or not text.strip():
            raise ValueError("A post must contain text.")
        conversation = await self._load(Permission.WRITE)
        if conversation.revision is None or conversation.revision != expected_revision:
            raise ConversationConflict(self.conversation_id)
        conversation.messages.append(
            ModelRequest(
                parts=[UserPromptPart(text)],
                conversation_id=self.conversation_id,
                metadata={_ACTOR: self.actor_id},
            )
        )
        await self.store.save(conversation, scope=self.scope)
        return conversation.revision
