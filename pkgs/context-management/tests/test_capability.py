import re
from pathlib import Path

import pytest
from pydantic_ai import Agent
from pydantic_ai.capabilities import CompactionThreshold
from pydantic_ai.messages import (
    CompactionPart,
    ModelMessage,
    ModelMessagesTypeAdapter,
    ModelRequest,
    ModelResponse,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.models.test import TestModel as OfflineModel

from pydantic_ai_context_management import RecoverableToolResults, SQLiteArchive

pytestmark = pytest.mark.asyncio


def history(output: str) -> list[ModelMessage]:
    return [
        ModelRequest(parts=[UserPromptPart("Submit the report once.")]),
        ModelResponse(parts=[ToolCallPart("submit", {}, "a")]),
        ModelRequest(parts=[ToolReturnPart("submit", output, "a")]),
        ModelResponse(parts=[TextPart("Submitted."), ToolCallPart("status", {}, "b")]),
        ModelRequest(parts=[ToolReturnPart("status", "queued", "b")]),
        ModelResponse(parts=[TextPart("Waiting for approval.")]),
        ModelRequest(parts=[UserPromptPart("What was the receipt number?")]),
    ]


def tool_outputs(messages: list[ModelMessage]) -> list[str]:
    return [
        part.model_response_str()
        for msg in messages
        for part in msg.parts
        if isinstance(part, ToolReturnPart)
    ]


async def test_recover_after_reload_without_resubmitting(tmp_path: Path) -> None:
    path = tmp_path / "archive.db"
    output = "Receipt: 57231\n" + "details\n" * 400
    original = history(output)
    agent = Agent(
        OfflineModel(call_tools=[]),
        capabilities=[
            RecoverableToolResults(
                archive=SQLiteArchive(path), keep_pairs=1, min_clear_tokens=100
            )
        ],
    )
    compacted = await agent.compact_history(
        original, conversation_id="report", user_id="sam"
    )
    assert tool_outputs(original) == [output, "queued"]
    payload = ModelMessagesTypeAdapter.dump_json(compacted.all_messages())
    assert b"57231" not in payload
    assert b"Call the tool again" not in payload
    assert b"Submit the report once." in payload
    assert b"Waiting for approval." in payload
    assert len(payload) < len(ModelMessagesTypeAdapter.dump_json(original))
    restored = ModelMessagesTypeAdapter.validate_json(payload)

    def recover(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        assert [tool.name for tool in info.function_tools] == ["context_read"]
        outputs = tool_outputs(messages)
        assert outputs[1] == "queued"
        if len(outputs) == 2:
            match = re.search(r'context_read\(ref="([a-f0-9]+)"\)', outputs[0])
            assert match
            return ModelResponse(
                parts=[ToolCallPart("context_read", {"ref": match[1]})]
            )
        assert "Receipt: 57231" in outputs[2]
        return ModelResponse(parts=[TextPart("57231")])

    resumed = Agent(
        FunctionModel(recover),
        capabilities=[RecoverableToolResults(archive=SQLiteArchive(path))],
    )
    result = await resumed.run(
        None, message_history=restored, conversation_id="report", user_id="sam"
    )
    assert result.output == "57231"

    # Reading a page should not cause that page to be archived recursively.
    clean = Agent(
        OfflineModel(call_tools=[]),
        capabilities=[
            RecoverableToolResults(
                archive=SQLiteArchive(path), keep_pairs=0, min_clear_tokens=100
            )
        ],
    )
    again = await clean.compact_history(
        result.all_messages(), conversation_id="report", user_id="sam"
    )
    outputs = tool_outputs(again.all_messages())
    assert outputs[0] == tool_outputs(restored)[0]
    assert "Repeat context_read" in outputs[2]


async def test_repeated_compaction_preserves_prior_summary_and_references(
    tmp_path: Path,
) -> None:
    agent = Agent(
        OfflineModel(call_tools=[]),
        capabilities=[
            RecoverableToolResults(
                archive=SQLiteArchive(tmp_path / "archive.db"),
                keep_pairs=1,
                min_clear_tokens=100,
            )
        ],
    )
    prior = ModelRequest(
        parts=[CompactionPart(content="Do not publish.", kind="truncation")]
    )
    first = await agent.compact_history(
        [prior, *history("first" * 1000)], conversation_id="report"
    )
    old_ref = tool_outputs(first.all_messages())[0]
    second = await agent.compact_history(
        [*first.all_messages(), *history("second" * 1000)[1:]], conversation_id="report"
    )
    assert tool_outputs(second.all_messages())[0] == old_ref
    assert "second" not in tool_outputs(second.all_messages())[2]
    notes = [
        p.content
        for m in second.all_messages()
        for p in m.parts
        if isinstance(p, CompactionPart)
    ]
    assert len(notes) == 1 and notes[0]
    assert notes[0].startswith("Do not publish.")
    assert notes[0].count("Use context_read") == 1
    third = await agent.compact_history(second.all_messages(), conversation_id="report")
    assert not third.compactions


async def test_below_threshold_does_not_create_archive(tmp_path: Path) -> None:
    path = tmp_path / "archive.db"
    agent = Agent(
        OfflineModel(call_tools=[]),
        capabilities=[
            RecoverableToolResults(archive=SQLiteArchive(path), keep_pairs=1)
        ],
    )
    result = await agent.compact_history(history("short"), conversation_id="report")
    assert not result.compactions
    assert not path.exists()


async def test_automatic_threshold_with_excluded_tool(tmp_path: Path) -> None:
    agent = Agent(
        OfflineModel(call_tools=[]),
        capabilities=[
            CompactionThreshold(tokens=500),
            RecoverableToolResults(
                archive=SQLiteArchive(tmp_path / "archive.db"),
                keep_pairs=0,
                exclude_tools=frozenset({"status"}),
            ),
        ],
    )
    result = await agent.run(
        "Continue",
        message_history=history("large" * 5000)[:-1],
        conversation_id="report",
    )
    assert [record.handler for record in result.compactions] == [
        "recoverable_tool_results"
    ]
    old, latest = tool_outputs(result.all_messages())
    assert "context_read" in old
    assert latest == "queued"


async def test_storage_failure_never_replaces_original(tmp_path: Path) -> None:
    bad_path = tmp_path / "missing" / "archive.db"
    agent = Agent(
        OfflineModel(call_tools=[]),
        capabilities=[
            RecoverableToolResults(archive=SQLiteArchive(bad_path), keep_pairs=1)
        ],
    )
    original = history("large" * 5000)
    with pytest.raises(FileNotFoundError):
        await agent.compact_history(original, conversation_id="report")
    assert tool_outputs(original)[0] == "large" * 5000
