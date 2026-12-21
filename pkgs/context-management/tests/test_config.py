from pathlib import Path

import pytest
from pydantic import ValidationError
from pydantic_ai import Agent
from pydantic_ai.models.test import TestModel as OfflineModel

from pydantic_ai_context_management import (
    CompactionTuning,
    Strategy,
    context_management,
)
from pydantic_ai_context_management.replay import conversation


@pytest.mark.parametrize(
    "raw",
    ['{"threshold_tokens":0}', '{"fanout":1}', '{"keep_pairs":"3"}', '{"keep_turn":1}'],
)
def test_tuning_rejects_invalid_settings(raw: str) -> None:
    with pytest.raises(ValidationError):
        CompactionTuning.model_validate_json(raw)


def test_lcm_never_sends_history_to_an_implicit_provider(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="explicit summary_model"):
        context_management(archive=tmp_path / "archive.db", strategy="lcm")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("strategy", "handler"),
    [
        ("native", "sliding_window"),
        ("recoverable", "recoverable_tool_results"),
        ("transparent", "transparent"),
        ("lcm", "hierarchical"),
    ],
)
async def test_threshold_routes_to_selected_handler(
    tmp_path: Path, strategy: Strategy, handler: str
) -> None:
    path = tmp_path / "archive.db"
    agent = Agent(
        OfflineModel(call_tools=[]),
        capabilities=[
            context_management(
                archive=path,
                strategy=strategy,
                threshold_tokens=6000,
                summary_model=OfflineModel(custom_output_text="Checked batches.")
                if strategy == "lcm"
                else None,
            )
        ],
    )
    result = await agent.run(
        "Continue.", message_history=conversation(), conversation_id="reports"
    )
    assert [record.handler for record in result.compactions] == [handler]
    assert path.exists() == (strategy != "native")
