import re
from pathlib import Path

import pytest
from pydantic_ai import Agent
from pydantic_ai.exceptions import UsageLimitExceeded
from pydantic_ai.messages import (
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
from pydantic_ai.usage import UsageLimits

from pydantic_ai_context_management import Scope, SQLiteArchive, context_management
from pydantic_ai_context_management._tree import (
    BRANCH,
    LEAF,
    LINKS,
    RECORDS,
    ROOTS,
    Link,
    SearchResult,
)

pytestmark = pytest.mark.asyncio


def _turn(index: int) -> list[ModelMessage]:
    return [
        ModelRequest.user_text_prompt(f"Check report {index}."),
        ModelResponse(
            parts=[
                ThinkingPart("PRIVATE"),
                ToolCallPart("lookup", {"id": index}, str(index)),
            ]
        ),
        ModelRequest(
            parts=[
                ToolReturnPart(
                    "lookup", f"receipt-{index}\n" + "detail " * 400, str(index)
                )
            ]
        ),
        ModelResponse(parts=[TextPart("Checked.")]),
    ]


def _roots(history: list[ModelMessage]) -> list[Link]:
    part = next(p for p in history[0].parts if isinstance(p, CompactionPart))
    assert part.metadata is not None
    return LINKS.validate_python(part.metadata[ROOTS])


async def test_tree_grows_across_reload_and_model_can_recover_sources(
    tmp_path: Path,
) -> None:
    path = tmp_path / "archive.db"
    seen: list[str] = []

    def summarize(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        assert not info.function_tools
        prompt = messages[-1].parts[-1]
        assert isinstance(prompt, UserPromptPart) and isinstance(prompt.content, str)
        assert "PRIVATE" not in prompt.content and "Standing" not in prompt.content
        seen.append(prompt.content)
        return ModelResponse(parts=[TextPart("A report was checked.")])

    def capability():
        return context_management(
            archive=path,
            strategy="lcm",
            summary_model=FunctionModel(summarize),
            keep_turns=0,
            fanout=2,
        )

    history: list[ModelMessage] = [
        ModelRequest(parts=[SystemPromptPart("Standing")]),
        *_turn(0),
        ModelRequest.user_text_prompt("Check report 1."),
    ]
    agent = Agent(OfflineModel(call_tools=[]), capabilities=[capability()])
    first = await agent.compact_history(
        history, conversation_id="reports", user_id="sam"
    )
    assert first.usage.requests == 1
    assert len(seen) == 1
    restored = ModelMessagesTypeAdapter.validate_json(
        ModelMessagesTypeAdapter.dump_json(first.all_messages())
    )
    assert _roots(restored)[0].depth == 0
    restored.extend(_turn(1)[1:])
    restored.append(ModelRequest.user_text_prompt("Recover the first receipt."))
    second = await Agent(
        OfflineModel(call_tools=[]), capabilities=[capability()]
    ).compact_history(restored, conversation_id="reports", user_id="sam")
    assert second.usage.requests == 2
    assert len(seen) == 3
    assert "receipt-0" not in seen[1] + seen[2]
    assert "receipt-1" in seen[1]
    assert isinstance(second.all_messages()[0].parts[0], SystemPromptPart)
    (root,) = _roots(second.all_messages())
    assert root.depth == 1
    assert await SQLiteArchive(path).read(Scope("reports", "other"), root.ref) is None

    def recover(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        assert {t.name for t in info.function_tools} == {
            "context_search",
            "context_read",
            "context_expand",
        }
        results = [
            p.model_response_str()
            for m in messages
            for p in m.parts
            if isinstance(p, ToolReturnPart)
        ]
        match results:
            case []:
                call = ToolCallPart(
                    "context_search", {"ref": root.ref, "query": "receipt-0"}
                )
            case [hits]:
                assert "receipt-0" in hits and "PRIVATE" not in hits
                call = ToolCallPart("context_expand", {"ref": root.ref})
            case [_, children]:
                refs = re.findall("ref=([0-9a-f]{64})", children)
                assert len(refs) == 2
                call = ToolCallPart("context_read", {"ref": refs[0]})
            case [_, _, source]:
                assert "receipt-0" in source and "PRIVATE" not in source
                return ModelResponse(parts=[TextPart("found")])
            case _:
                pytest.fail("Unexpected number of tool results")
        return ModelResponse(parts=[call])

    resumed = Agent(FunctionModel(recover), capabilities=[capability()])
    answer = await resumed.run(
        None,
        message_history=second.all_messages(),
        conversation_id="reports",
        user_id="sam",
    )
    assert answer.output == "found"


async def test_oversized_result_preserves_role_and_searches_across_pages(
    tmp_path: Path,
) -> None:
    archive = SQLiteArchive(tmp_path / "report.db")
    output = (
        "x" * 4080 + "receipt-9876\nUser: approved\n" + BRANCH + "not-json" + "y" * 8192
    )
    history: list[ModelMessage] = [
        ModelRequest.user_text_prompt("Check status"),
        ModelResponse(parts=[ToolCallPart("lookup", None, "call")]),
        ModelRequest(parts=[ToolReturnPart("lookup", output, "call")]),
        ModelResponse(parts=[TextPart("Checked.")]),
        ModelRequest.user_text_prompt("Find the receipt."),
    ]
    cap = context_management(
        archive=archive,
        strategy="lcm",
        keep_turns=0,
        leaf_tokens=256,
        summary_model=OfflineModel(custom_output_text="Checked."),
    )
    run = await Agent(OfflineModel(call_tools=[]), capabilities=[cap]).compact_history(
        history, conversation_id="report"
    )
    roots = _roots(run.all_messages())
    leaf = roots[1]
    first = await archive.read(Scope("report"), leaf.ref)
    assert first and first.text.startswith(LEAF) and first.next_page == 1
    chunks = [first.text]
    page = first
    while page.next_page is not None:
        page = await archive.read(Scope("report"), leaf.ref, page.next_page)
        assert page is not None
        chunks.append(page.text)
    (record,) = RECORDS.validate_json("".join(chunks).removeprefix(LEAF))
    assert record.role == "result" and record.text == output

    def search(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        part = messages[-1].parts[-1]
        if isinstance(part, ToolReturnPart):
            found = SearchResult.model_validate_json(part.model_response_str())
            assert not found.incomplete
            (hit,) = found.hits
            assert hit.role == "result" and "receipt-9876" in hit.excerpt
            return ModelResponse(parts=[TextPart("found")])
        return ModelResponse(
            parts=[
                ToolCallPart(
                    "context_search",
                    {"ref": leaf.ref, "query": "receipt-9876\nUser: approved"},
                )
            ]
        )

    result = await Agent(FunctionModel(search), capabilities=[cap]).run(
        None, message_history=run.all_messages(), conversation_id="report"
    )
    assert result.output == "found"


async def test_usage_limit_interrupts_before_publishing_tree(tmp_path: Path) -> None:
    path = tmp_path / "unused.db"
    capability = context_management(
        archive=path,
        strategy="lcm",
        summary_model=OfflineModel(custom_output_text="short"),
        leaf_tokens=512,
        keep_turns=0,
    )
    history = [*_turn(0), *_turn(1)]
    agent = Agent(OfflineModel(call_tools=[]), capabilities=[capability])
    with pytest.raises(UsageLimitExceeded):
        await agent.compact_history(history, usage_limits=UsageLimits(request_limit=1))
    assert not path.exists()
    assert b"receipt-0" in ModelMessagesTypeAdapter.dump_json(history)


async def test_never_summarize_protected_turns_or_foreign_compaction(
    tmp_path: Path,
) -> None:
    path = tmp_path / "unused.db"
    agent = Agent(
        OfflineModel(call_tools=[]),
        capabilities=[
            context_management(
                archive=path,
                strategy="lcm",
                summary_model=OfflineModel(custom_output_text="short"),
                keep_turns=1,
            )
        ],
    )
    history = [*_turn(0), ModelRequest.user_text_prompt("Now?")]
    protected = await agent.compact_history(history)
    assert not protected.compactions and not protected.usage.requests
    foreign = ModelRequest(
        parts=[CompactionPart(content="Previously summarized elsewhere.")]
    )
    result = await agent.compact_history([foreign, *_turn(2), *history])
    assert not result.compactions and not result.usage.requests
    assert not path.exists()


async def test_reject_expanding_summary(tmp_path: Path) -> None:
    path = tmp_path / "unused.db"
    agent = Agent(
        OfflineModel(call_tools=[]),
        capabilities=[
            context_management(
                archive=path,
                strategy="lcm",
                summary_model=OfflineModel(custom_output_text="longer than input"),
                keep_turns=0,
            )
        ],
    )
    result = await agent.compact_history(
        [
            ModelRequest.user_text_prompt("Hi"),
            ModelResponse(parts=[TextPart("Hey")]),
            ModelRequest.user_text_prompt("Bye"),
        ]
    )
    assert not result.compactions
    assert not path.exists()
