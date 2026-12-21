# pydantic-ai-multiplayer

People can read and add text posts to an existing Pydantic AI conversation. The library does not run an agent. It only shows posts written with its reserved `pydantic_ai_multiplayer.actor_id` request metadata. Other messages stay in the store.

```sh
uv add 'git+https://github.com/h0rv/pydantic-ai-bots.git#subdirectory=pkgs/multiplayer'
```

Your server supplies a `ConversationStore`, authenticates each person and implements `AccessPolicy.permission` for each `(actor_id, scope, conversation_id)`. Return `Permission.READ`, `Permission.WRITE` (which includes reading), or `None`. Create the conversation once with `await store.save(Conversation(conversation_id="topic"), scope="team")`.

```python
from pydantic_ai_multiplayer import SharedConversation

room = SharedConversation(
    store=store,
    policy=policy,
    scope="team",
    conversation_id="topic",
    actor_id=authenticated_user.id,
)
snapshot = await room.read()
revision = await room.post("Can we meet tomorrow?", expected_revision=snapshot.revision)
```

Use the revision the person saw. On `pydantic_ai.conversation_store.ConversationConflict`, reload and let them decide whether to submit again. Missing, hidden and denied conversations raise `PermissionError`. Grants are checked on each operation, not atomically with the store. Keep the store, actor binding and metadata under server control. Do not reuse conversation IDs with old grants. Treat posts as untrusted input if you later send history to a model.

## Pax

Run `uv sync --extra pax` from `pkgs/multiplayer`. In a private Pax `Commands` registry, register `shared_command(room)` from `pydantic_ai_multiplayer.pax`. Use `/shared` to read, then `/shared REVISION TEXT` to post. The command never lists, opens or shares Pax sessions. Do not reuse its registry across people. Anyone who sees that terminal or its logs may see the posts. This adapter does not secure other Pax commands or provide a shared Pax server.

Run `uv run --all-extras pytest` for SQLite and offline Pax tests.
