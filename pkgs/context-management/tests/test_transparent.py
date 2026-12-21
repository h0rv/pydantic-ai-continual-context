from pathlib import Path

import pytest
from pydantic_ai import Agent
from pydantic_ai.capabilities import CompactionThreshold
from pydantic_ai.messages import (
    BinaryContent,
    CompactionPart,
    ModelMessage,
    ModelMessagesTypeAdapter,
    ModelRequest,
    ModelResponse,
    SystemPromptPart,
    TextPart,
    ThinkingPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.models.test import TestModel as OfflineModel

from pydantic_ai_context_management.archive import Scope, SQLiteArchive, reference
from pydantic_ai_context_management.transparent import TransparentCompaction

pytestmark = pytest.mark.asyncio


def turn(output: str) -> list[ModelMessage]:
    return [
        ModelRequest(parts=[UserPromptPart("  Submit once.\n")]),
        ModelResponse(
            parts=[
                ThinkingPart("private"),
                TextPart("Before.\n"),
                ToolCallPart("submit", {"id": 12}, "a"),
            ]
        ),
        ModelRequest(parts=[ToolReturnPart("submit", output, "a")]),
        ModelResponse(parts=[TextPart("  Done.")]),
    ]


async def test_compact_and_read_after_reload(tmp_path: Path) -> None:
    archive = SQLiteArchive(tmp_path / "archive.db")
    policy = TransparentCompaction[None](archive=archive)
    agent = Agent(OfflineModel(call_tools=[]), capabilities=[policy])
    system = SystemPromptPart("Always confirm.")
    output = "Receipt 257\n" + "details " * 1500
    old = turn(output)
    assert isinstance(old[0], ModelRequest)
    old[0] = ModelRequest(parts=[system, *old[0].parts])
    tail = [
        *turn("recent"),
        *turn("latest"),
        ModelRequest(parts=[UserPromptPart("Receipt?")]),
    ]
    original = [*old, *tail]
    before = ModelMessagesTypeAdapter.dump_json(original)
    result = await agent.compact_history(original, conversation_id="c", user_id="u")
    assert [r.handler for r in result.compactions] == ["transparent"]
    assert ModelMessagesTypeAdapter.dump_json(original) == before
    compacted = result.all_messages()
    assert compacted[0].parts[0] == system
    assert compacted[-len(tail) : -1] == tail[:-1]
    assert compacted[-1].parts == tail[-1].parts
    payload = ModelMessagesTypeAdapter.dump_json(compacted)
    assert payload.count(b"private") == 2 and b"Receipt 257" not in payload
    restored = ModelMessagesTypeAdapter.validate_json(payload)
    parts = [p for m in restored[: -len(tail)] for p in m.parts]
    assert [type(p) for p in parts] == [
        SystemPromptPart,
        CompactionPart,
        UserPromptPart,
        TextPart,
        TextPart,
        TextPart,
    ]
    assert parts[2] == old[0].parts[1]
    assert parts[3] == old[1].parts[1]
    assert parts[5] == old[3].parts[0]
    ref = reference(output)
    assert isinstance(parts[4], TextPart)
    assert 'submit({"id":12})' in parts[4].content
    assert f'context_read(ref="{ref}")' in parts[4].content
    assert await archive.read(Scope("c", "other"), ref) is None

    def recover(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        assert [tool.name for tool in info.function_tools] == ["context_read"]
        last = messages[-1].parts[-1]
        if isinstance(last, UserPromptPart):
            return ModelResponse(parts=[ToolCallPart("context_read", {"ref": ref})])
        assert isinstance(last, ToolReturnPart)
        assert "Receipt 257" in last.model_response_str()
        return ModelResponse(parts=[TextPart("257")])

    resumed = Agent(FunctionModel(recover), capabilities=[policy])
    answer = await resumed.run(
        None, message_history=restored, conversation_id="c", user_id="u"
    )
    assert answer.output == "257"


async def test_automatic_then_repeated_compaction(tmp_path: Path) -> None:
    agent = Agent(
        OfflineModel(call_tools=[]),
        capabilities=[
            CompactionThreshold(tokens=500),
            TransparentCompaction(
                archive=SQLiteArchive(tmp_path / "archive.db"), keep_turns=0
            ),
        ],
    )
    prior = ModelRequest(parts=[CompactionPart(content="Earlier facts.")])
    first = await agent.run(
        "Continue", message_history=[prior, *turn("one" * 4000)], conversation_id="c"
    )
    assert len(first.compactions) == 1
    second = await agent.compact_history(
        [
            *first.all_messages(),
            *turn("two" * 4000),
            ModelRequest(parts=[UserPromptPart("Now")]),
        ],
        conversation_id="c",
    )
    assert len(second.compactions) == 1
    payload = ModelMessagesTypeAdapter.dump_json(second.all_messages())
    for text in [
        "Earlier facts.",
        "Use context_read",
        reference("one" * 4000),
        reference("two" * 4000),
    ]:
        assert payload.count(text.encode()) == 1
    third = await agent.compact_history(second.all_messages(), conversation_id="c")
    assert not third.compactions


async def test_finished_history_without_current_prompt(tmp_path: Path) -> None:
    archive = SQLiteArchive(tmp_path / "archive.db")
    agent = Agent(
        OfflineModel(call_tools=[]),
        capabilities=[TransparentCompaction(archive=archive, keep_turns=0)],
    )
    output = "receipt " * 1500
    result = await agent.compact_history(turn(output), conversation_id="c")
    assert reference(output).encode() in ModelMessagesTypeAdapter.dump_json(
        result.all_messages()
    )
    assert result.all_messages()[-1].parts[-1] == TextPart("  Done.")


async def test_parallel_calls_keep_order_and_long_arguments(tmp_path: Path) -> None:
    archive = SQLiteArchive(tmp_path / "archive.db")
    agent = Agent(
        OfflineModel(call_tools=[]),
        capabilities=[TransparentCompaction(archive=archive, keep_turns=0)],
    )
    call = ToolCallPart("submit", {"body": "payload " * 2000}, "a")
    messages: list[ModelMessage] = [
        ModelRequest(parts=[UserPromptPart("Check both.")]),
        ModelResponse(parts=[call, TextPart("Next"), ToolCallPart("status", {}, "b")]),
        ModelRequest(
            parts=[
                ToolReturnPart("status", "queued", "b"),
                ToolReturnPart("submit", "ok", "a"),
            ]
        ),
        ModelResponse(parts=[TextPart("Done")]),
        ModelRequest(parts=[UserPromptPart("Continue")]),
    ]
    result = await agent.compact_history(messages, conversation_id="c")
    ref = reference(call.args_as_json_str())
    texts = [
        p.content
        for m in result.all_messages()
        for p in m.parts
        if isinstance(p, TextPart)
    ]
    assert ref in texts[0] and reference("ok") in texts[0]
    assert texts[1] == "Next"
    assert reference("queued") in texts[2]
    page = await archive.read(Scope("c"), ref)
    assert page and page.text.startswith('{"body":"payload ')


@pytest.mark.parametrize("case", ["mismatch", "small", "current", "file"])
async def test_declines_without_writing(tmp_path: Path, case: str) -> None:
    path = tmp_path / "archive.db"
    archive = SQLiteArchive(path)
    agent = Agent(
        OfflineModel(call_tools=[]),
        capabilities=[TransparentCompaction(archive=archive, keep_turns=0)],
    )
    big = "payload " * 2000
    messages = turn("short" if case == "small" else big)
    if case == "mismatch":
        messages[2] = ModelRequest(parts=[ToolReturnPart("submit", big, "other")])
    if case == "file":
        messages[2] = ModelRequest(
            parts=[
                ToolReturnPart(
                    "submit",
                    [big, BinaryContent(data=b"image", media_type="image/png")],
                    "a",
                )
            ]
        )
    if case == "current":
        messages.pop()
    else:
        messages.append(ModelRequest(parts=[UserPromptPart("Continue")]))
    result = await agent.compact_history(messages, conversation_id="c")
    assert not result.compactions
    assert not path.exists()
