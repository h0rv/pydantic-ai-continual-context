"""Optional commands for a private Pax registry bound to one person and room."""

from pydantic_ai.conversation_store import ConversationConflict
from pydantic_ai_pax.commands import Command

from pydantic_ai_multiplayer import SharedConversation


def shared_command(room: SharedConversation) -> Command:
    """Use /shared to read or /shared REVISION TEXT to post."""

    async def handle(args: list[str]) -> str:
        try:
            if not args:
                snapshot = await room.read()
                lines = [f"{p.actor_id!r}: {p.text!r}" for p in snapshot.posts]
                return "\n".join([*lines, f"Revision: {snapshot.revision}"])
            fields = args[0].split(maxsplit=1)
            if len(fields) != 2:
                return "Usage: /shared REVISION TEXT"
            revision = await room.post(fields[1], expected_revision=fields[0])
            return f"Posted. Revision: {revision}"
        except PermissionError:
            return "Conversation unavailable."
        except ConversationConflict:
            return "Conversation changed. Read /shared before posting again."

    return Command(
        name="shared",
        description="Read shared posts or add one with /shared REVISION TEXT.",
        handler=handle,
        raw=True,
    )
