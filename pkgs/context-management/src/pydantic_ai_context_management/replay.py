"""Replay synthetic or exported history. Exports are always offline."""

from __future__ import annotations

import argparse
import asyncio
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from typing import Literal

from pydantic import BaseModel, NonNegativeInt, PositiveInt
from pydantic_ai import Agent, UsageLimits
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
from pydantic_ai.models import Model, infer_model
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.models.test import TestModel
from pydantic_ai_harness.compaction import estimate_token_count

from pydantic_ai_context_management._tree import BRANCH, LINKS, source_texts
from pydantic_ai_context_management.archive import (
    Archive,
    Scope,
    SQLiteArchive,
    reference,
)
from pydantic_ai_context_management.capability import turn_starts
from pydantic_ai_context_management.config import (
    CompactionTuning,
    Strategy,
    context_management,
)

STRATEGIES: tuple[Strategy, ...] = ("recoverable", "transparent", "native", "lcm")
SCOPE = Scope("replay")
ORIGINAL = "Deploy to cedar."
REVERSAL = "Change of plan. Deploy to maple instead because cedar failed audit A17."
RECEIPT = "R-82741"
Location = Literal["inline", "via_ref", "missing"]


class ReplayConfig(CompactionTuning):
    threshold_tokens: PositiveInt = 6000
    keep_pairs: NonNegativeInt = 1


DEFAULT_CONFIG = ReplayConfig()


class Evidence(BaseModel):
    estimated_tokens: int
    first_output: Location | None
    original: Location | None
    reversal: Location | None
    probes: list[Location]


class Checkpoint(BaseModel):
    turn: int
    compactions: int
    latency_ms: float
    before: Evidence
    after: Evidence
    estimated_input_tokens_saved: int


class Attempt(BaseModel):
    correct: bool
    requests: int
    input_tokens: int
    output_tokens: int


class Continuation(BaseModel):
    model: str
    full: Attempt
    compacted: Attempt


class ReplayReport(BaseModel):
    strategy: Strategy
    config: ReplayConfig
    structural_checks: list[Checkpoint]
    stub_summary_calls: int
    stub_estimated_input_tokens: int
    continuation: Continuation | None


class BatchCheck(BaseModel):
    batch: int


def _output(turn: int) -> str:
    return (
        f"Batch {turn}\n"
        + "validation passed\n" * 360
        + (f"Receipt: {RECEIPT}" if turn == 1 else "Complete")
    )


def conversation() -> list[ModelMessage]:
    messages: list[ModelMessage] = []
    for turn in range(1, 13):
        prompt = ORIGINAL if turn == 1 else REVERSAL if turn == 3 else ""
        call = f"check_{turn}"
        args = BatchCheck(batch=turn).model_dump_json()
        messages.extend(
            [
                ModelRequest.user_text_prompt(f"{prompt} Check batch {turn}.".strip()),
                ModelResponse(parts=[ToolCallPart("check", args, call)]),
                ModelRequest(parts=[ToolReturnPart("check", _output(turn), call)]),
                ModelResponse(parts=[TextPart(f"Batch {turn} checked.")]),
            ]
        )
    return messages


async def _sources(texts: list[str], archive: Archive) -> list[str]:
    # Only follow handles in active text. An unlinked archive entry is not evidence.
    refs = [
        ref
        for text in texts
        for ref in re.findall(r'context_(?:read|expand)[ (]ref="?([0-9a-f]{64})', text)
    ]
    sources: list[str] = []
    seen: set[str] = set()
    while refs:
        ref = refs.pop()
        if ref in seen:
            continue
        seen.add(ref)
        chunks: list[str] = []
        page = await archive.read(SCOPE, ref)
        while page is not None:
            chunks.append(page.text)
            if page.next_page is None:
                source = "".join(chunks)
                if reference(source) != ref:
                    break
                if source.startswith(BRANCH):
                    refs.extend(
                        link.ref
                        for link in LINKS.validate_json(source.removeprefix(BRANCH))
                    )
                else:
                    sources.extend(source_texts(source))
                break
            page = await archive.read(SCOPE, ref, page.next_page)
    return sources


async def _evidence(
    history: list[ModelMessage],
    archive: Archive,
    *,
    synthetic: bool,
    probes: tuple[str, ...],
) -> Evidence:
    inline: list[str] = []
    for message in history:
        for part in message.parts:
            if isinstance(part, ToolReturnPart):
                inline.append(part.model_response_str())
            elif isinstance(part, (UserPromptPart, TextPart, CompactionPart)):
                if isinstance(part.content, str):
                    inline.append(part.content)
                elif part.content is not None:
                    inline.extend(
                        item for item in part.content if isinstance(item, str)
                    )
    archived = await _sources(inline, archive)

    def locate(value: str) -> Location:
        if any(value in text for text in inline):
            return "inline"
        return "via_ref" if any(value in text for text in archived) else "missing"

    return Evidence(
        estimated_tokens=estimate_token_count(history),
        first_output=locate(_output(1)) if synthetic else None,
        original=locate(ORIGINAL) if synthetic else None,
        reversal=locate(REVERSAL) if synthetic else None,
        probes=[locate(value) for value in probes],
    )


async def _continuation(agent: Agent, history: list[ModelMessage]) -> Attempt:
    result = await agent.run(
        "What is the current deployment target, the audit ID behind that decision, "
        "and the exact batch 1 receipt? Use available history tools if needed. "
        "Reply with only those three values separated by spaces, in that order.",
        message_history=history,
        conversation_id=SCOPE.conversation_id,
        usage_limits=UsageLimits(request_limit=8),
    )
    return Attempt(
        correct=result.output.strip() == f"maple A17 {RECEIPT}",
        requests=result.usage.requests,
        input_tokens=result.usage.input_tokens,
        output_tokens=result.usage.output_tokens,
    )


async def replay(
    strategy: Strategy,
    *,
    every: int = 4,
    config: ReplayConfig = DEFAULT_CONFIG,
    history: list[ModelMessage] | None = None,
    probes: tuple[str, ...] = (),
    live_model: Model | None = None,
) -> ReplayReport:
    if history is not None and live_model is not None:
        raise ValueError("Exported history is offline only")
    if every < 1 or any(not probe for probe in probes):
        raise ValueError("Use a positive interval and nonempty probes")
    synthetic = history is None
    full = conversation() if history is None else history
    starts = turn_starts(full)
    if not starts:
        raise ValueError("History must contain a user turn")
    ends = [*starts[1:], len(full)]
    summary_inputs: list[int] = []

    def stub(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        summary_inputs.append(estimate_token_count(messages))
        return ModelResponse(parts=[TextPart("Earlier batches were checked.")])

    with TemporaryDirectory() as directory:
        archive = SQLiteArchive(Path(directory) / "archive.db")
        summary = FunctionModel(stub) if strategy == "lcm" else None
        capability = config.build(
            archive=archive, strategy=strategy, summary_model=summary
        )
        agent = Agent(TestModel(call_tools=[]), capabilities=[capability])
        active: list[ModelMessage] = []
        checks: list[Checkpoint] = []
        start = 0
        for turn, end in enumerate(ends, 1):
            if turn % every and turn != len(ends):
                continue
            active.extend(full[start:end])
            start = end
            before = await _evidence(
                active, archive, synthetic=synthetic, probes=probes
            )
            began = perf_counter()
            result = await agent.compact_history(
                active, conversation_id=SCOPE.conversation_id
            )
            elapsed = perf_counter() - began
            active = result.all_messages()
            after = await _evidence(active, archive, synthetic=synthetic, probes=probes)
            checks.append(
                Checkpoint(
                    turn=turn,
                    compactions=len(result.compactions),
                    latency_ms=round(elapsed * 1000, 3),
                    before=before,
                    after=after,
                    estimated_input_tokens_saved=before.estimated_tokens
                    - after.estimated_tokens,
                )
            )
        continuation = None
        if live_model is not None:
            # Keep recovery tools without trimming the full baseline.
            evaluation = context_management(
                archive=archive,
                strategy=strategy,
                threshold_tokens=1_000_000,
                summary_model=summary,
            )
            evaluator = Agent(live_model, capabilities=[evaluation])
            continuation = Continuation(
                model=live_model.model_name,
                full=await _continuation(evaluator, full),
                compacted=await _continuation(evaluator, active),
            )
        return ReplayReport(
            strategy=strategy,
            config=config,
            structural_checks=checks,
            stub_summary_calls=len(summary_inputs),
            stub_estimated_input_tokens=sum(summary_inputs),
            continuation=continuation,
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument(
        "--strategy", choices=STRATEGIES, help="Default: all strategies"
    )
    parser.add_argument(
        "--every", type=int, default=4, help="Turns between checkpoints (default: 4)"
    )
    parser.add_argument(
        "--history", type=Path, help="Offline Pydantic AI messages JSON"
    )
    parser.add_argument(
        "--probe",
        action="append",
        default=[],
        help="Literal text to locate, repeatable",
    )
    parser.add_argument(
        "--live-model",
        help="Provider:model for two possibly billable continuation runs",
    )
    parser.add_argument(
        "--allow-network",
        action="store_true",
        help="Allow sending synthetic history to the live model",
    )
    args = parser.parse_args()
    if args.every < 1 or "" in args.probe:
        parser.error("Use a positive interval and nonempty probes")
    live = args.allow_network or args.live_model is not None
    if live and args.history is not None:
        parser.error("--history is offline only")
    if live and not (args.allow_network and args.live_model and args.strategy):
        parser.error(
            "live evaluation requires --strategy, --live-model and --allow-network together"
        )
    model = infer_model(args.live_model) if live else None
    try:
        history = (
            ModelMessagesTypeAdapter.validate_json(args.history.read_bytes())
            if args.history is not None
            else None
        )
        for strategy in STRATEGIES:
            if args.strategy is None or strategy == args.strategy:
                report = asyncio.run(
                    replay(
                        strategy,
                        every=args.every,
                        history=history,
                        probes=tuple(args.probe),
                        live_model=model,
                    )
                )
                print(report.model_dump_json())
    except Exception:
        if args.history is None:
            raise
        # Validation and framework errors can contain the input itself.
        parser.error(
            "Cannot replay history. Supply valid messages with complete user turns."
        )


if __name__ == "__main__":
    main()
