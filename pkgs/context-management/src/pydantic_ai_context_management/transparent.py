"""Deterministic compaction that keeps the conversation in its original roles."""

from dataclasses import dataclass

from pydantic_ai import RunContext
from pydantic_ai.capabilities import (
    AbstractCapability,
    CompactionRequest,
    CompactionResult,
)
from pydantic_ai.messages import (
    CompactionPart,
    ModelMessage,
    ModelRequest,
    ModelResponse,
    SystemPromptPart,
    TextPart,
    ThinkingPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.tools import AgentDepsT as Deps
from pydantic_ai.toolsets import FunctionToolset
from pydantic_ai_harness.compaction import estimate_token_count

from pydantic_ai_context_management.archive import Archive, ArchiveEntry
from pydantic_ai_context_management.capability import (
    _scope,
    archive_toolset,
    protected_tail,
)

_NOTE = "Use context_read for archived data. Do not repeat actions to recover results."


def _signature(
    call: ToolCallPart, result: ToolReturnPart, pending: list[ArchiveEntry]
) -> TextPart:
    def link(text: str) -> str:
        entry = ArchiveEntry(text=text)
        pending.append(entry)
        return f'context_read(ref="{entry.ref}")'

    args = call.args_as_json_str()
    if call.tool_name == "context_read" and result.outcome == "success":
        # The original reference and page are already in the call.
        return TextPart(f"[context_read({args}) -> {result.outcome}]")
    if len(args) > 120:
        args = f"arguments: {link(args)}"
    output = link(result.model_response_str(wrap_if_error=False))
    return TextPart(f"[{call.tool_name}({args}) -> {result.outcome}: {output}]")


@dataclass(frozen=True, slots=True)
class _PendingCall:
    position: int
    call: ToolCallPart


def _prune(
    older: list[ModelMessage], pending: list[ArchiveEntry]
) -> tuple[list[ModelMessage], CompactionPart] | None:
    system: list[SystemPromptPart] = []
    previous = ""
    history: list[ModelMessage] = []
    assistant: list[TextPart] = []
    calls: list[_PendingCall] = []
    removed = False
    for message in older:
        if calls and (
            not isinstance(message, ModelRequest)
            or not all(isinstance(p, ToolReturnPart) for p in message.parts)
        ):
            return None
        for part in message.parts:
            match part:
                case SystemPromptPart(scope="conversation") if (
                    not history and not previous
                ):
                    system.append(part)
                case CompactionPart(
                    provider_name=None, encrypted_content=None, content=str(text)
                ) if not history and not previous and isinstance(message, ModelRequest):
                    previous = text
                case UserPromptPart() if not calls:
                    if assistant:
                        history.append(ModelResponse(parts=assistant))
                        assistant = []
                    history.append(ModelRequest(parts=[part]))
                case TextPart() if history:
                    assistant.append(part)
                case ThinkingPart() if history:
                    removed = True
                case ToolCallPart() if history:
                    if any(c.call.tool_call_id == part.tool_call_id for c in calls):
                        return None
                    # Parallel results can arrive in a different order.
                    calls.append(_PendingCall(len(assistant), part))
                    assistant.append(TextPart(""))
                case ToolReturnPart() if not part.files:
                    match_call = next(
                        (c for c in calls if c.call.tool_call_id == part.tool_call_id),
                        None,
                    )
                    if (
                        match_call is None
                        or match_call.call.tool_name != part.tool_name
                    ):
                        return None
                    calls.remove(match_call)
                    assistant[match_call.position] = _signature(
                        match_call.call, part, pending
                    )
                    removed = True
                case _:
                    return None
    if calls or not removed:
        return None
    if assistant:
        history.append(ModelResponse(parts=assistant))
    if not previous.endswith(_NOTE):
        previous = f"{previous}\n\n{_NOTE}" if previous else _NOTE
    note = CompactionPart(content=previous, kind="truncation")
    return [ModelRequest(parts=[*system, note]), *history], note


@dataclass(kw_only=True)
class TransparentCompaction(AbstractCapability[Deps]):
    """Keep dialogue verbatim and replace completed tool exchanges with signatures."""

    archive: Archive
    keep_turns: int = 2
    min_clear_tokens: int = 1024

    def __post_init__(self) -> None:
        if self.keep_turns < 0 or self.min_clear_tokens < 0:
            raise ValueError("keep_turns and min_clear_tokens must be nonnegative")

    def get_toolset(self) -> FunctionToolset[Deps]:
        return archive_toolset(self.archive)

    async def compact_history(
        self, ctx: RunContext[Deps], request: CompactionRequest
    ) -> CompactionResult | None:
        boundary = protected_tail(request.messages, self.keep_turns)
        tail = request.messages[boundary:]
        if not boundary or any(
            isinstance(p, CompactionPart) for m in tail for p in m.parts
        ):
            return None
        older = request.messages[:boundary]
        pending: list[ArchiveEntry] = []
        result = _prune(older, pending)
        if result is None:
            return None
        prefix, note = result
        savings = estimate_token_count(older) - estimate_token_count(prefix)
        if savings < max(1, self.min_clear_tokens):
            return None
        if pending:
            await self.archive.save(_scope(ctx), pending)
        return CompactionResult(
            messages=[*prefix, *tail],
            part=note,
            handler="transparent",
            kept_from=len(prefix),
        )
