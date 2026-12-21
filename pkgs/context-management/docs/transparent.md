# Transparent compaction

Use `TransparentCompaction` when you want to keep the exact words of a conversation but no longer need every tool result in the prompt. It makes no model calls.

```python
from pathlib import Path

from pydantic_ai import Agent
from pydantic_ai_context_management import context_management

agent = Agent(
    capabilities=[
        context_management(
            archive=Path.home() / "context.db",
            strategy="transparent",
            threshold_tokens=50_000,
            keep_turns=2,
            min_clear_tokens=1024,
        ),
    ],
)
```

In this example, the agent requests compaction once the estimated prompt exceeds 50,000 tokens. You can also call `await agent.compact_history(history, conversation_id="report", user_id="sam")` yourself. Save the returned `all_messages()` and use the same conversation and user IDs when you resume.

## What stays in the prompt

The agent keeps the standing system prompt, the current turn and the last `keep_turns` completed turns. A turn starts with a user prompt, not a tool return. Even with `keep_turns=0`, the agent keeps the current turn. The default is two completed turns.

For earlier turns, the agent keeps user prompts and visible assistant text in order and in their original roles. It groups assistant text from the same turn into one response and drops thinking parts. It replaces each completed call and result with a line like this:

```text
[submit({"id":12}) -> success: context_read(ref="...")]
```

The reference identifies the text the tool returned. For arguments longer than 120 characters, a separate reference replaces the JSON arguments. The model can call `context_read` and follow `next_page` to recover the text without repeating the action. For earlier `context_read` calls, the agent keeps the original arguments instead of archiving another copy of the page. Use only one capability that registers `context_read` on an agent.

## When the history stays unchanged

The estimated savings must be positive and reach `min_clear_tokens` (1024 by default). Both settings accept nonnegative integers. A conversation made mostly of user and assistant text may still exceed the model's context window.

The agent declines compaction if it cannot identify a safe turn boundary or match older calls to their returns. It also declines for older tool results with files, provider compaction records and unsupported message parts. A readable summary at the start stays in the history once. The archive stores text, not the original message metadata or private reasoning. Treat it as sensitive conversation data.
