"""Shared tuning for applications, Pax, and offline replays."""

from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, NonNegativeInt, PositiveInt
from pydantic_ai.capabilities import (
    AbstractCapability,
    CombinedCapability,
    CompactionThreshold,
)
from pydantic_ai.models import Model
from pydantic_ai.tools import AgentDepsT as Deps
from pydantic_ai_harness.compaction import SlidingWindowCompaction

from pydantic_ai_context_management.archive import Archive, SQLiteArchive
from pydantic_ai_context_management.capability import RecoverableToolResults
from pydantic_ai_context_management.lcm import HierarchicalCompaction
from pydantic_ai_context_management.transparent import TransparentCompaction

Strategy = Literal["recoverable", "transparent", "lcm", "native"]


class CompactionTuning(BaseModel, frozen=True, strict=True, extra="forbid"):
    threshold_tokens: PositiveInt = Field(
        default=32_000, description="Compact above this many tokens."
    )
    keep_pairs: NonNegativeInt = Field(
        default=3, description="Recent tool results to keep in recoverable mode."
    )
    min_clear_tokens: NonNegativeInt = Field(
        default=1024, description="Minimum savings for recoverable or transparent mode."
    )
    keep_turns: NonNegativeInt = Field(
        default=2, description="Recent turns to keep in transparent or LCM mode."
    )
    leaf_tokens: int = Field(
        default=4000,
        ge=64,
        le=32_000,
        description="Token target for each initial LCM summary block.",
    )
    fanout: int = Field(
        default=4,
        ge=2,
        le=16,
        description="Number of summaries to combine at each LCM level.",
    )

    def build(
        self,
        *,
        archive: Archive | Path,
        strategy: Strategy = "recoverable",
        summary_model: str | Model | None = None,
    ) -> CombinedCapability[Deps]:
        store = SQLiteArchive(archive) if isinstance(archive, Path) else archive
        handler: AbstractCapability[Deps]
        match strategy:
            case "recoverable":
                handler = RecoverableToolResults(
                    archive=store,
                    keep_pairs=self.keep_pairs,
                    min_clear_tokens=self.min_clear_tokens,
                )
            case "transparent":
                handler = TransparentCompaction(
                    archive=store,
                    keep_turns=self.keep_turns,
                    min_clear_tokens=self.min_clear_tokens,
                )
            case "native":
                handler = SlidingWindowCompaction(
                    keep_tokens=max(1, self.threshold_tokens // 2)
                )
            case "lcm":
                if summary_model is None or (
                    isinstance(summary_model, str) and not summary_model.strip()
                ):
                    raise ValueError("LCM requires an explicit summary_model")
                handler = HierarchicalCompaction(
                    archive=store,
                    summary_model=summary_model,
                    leaf_tokens=self.leaf_tokens,
                    fanout=self.fanout,
                    keep_turns=self.keep_turns,
                )
            case _:
                raise ValueError(f"Unknown strategy: {strategy}")
        return CombinedCapability(
            [
                CompactionThreshold(tokens=self.threshold_tokens, capability=handler),
                handler,
            ]
        )


def context_management(
    *,
    archive: Archive | Path,
    strategy: Strategy = "recoverable",
    threshold_tokens: int = 32_000,
    keep_pairs: int = 3,
    min_clear_tokens: int = 1024,
    summary_model: str | Model | None = None,
    leaf_tokens: int = 4000,
    fanout: int = 4,
    keep_turns: int = 2,
) -> CombinedCapability[Deps]:
    """Build one agent capability. A Path selects SQLite. Only LCM calls a model."""
    tuning = CompactionTuning(
        threshold_tokens=threshold_tokens,
        keep_pairs=keep_pairs,
        min_clear_tokens=min_clear_tokens,
        keep_turns=keep_turns,
        leaf_tokens=leaf_tokens,
        fanout=fanout,
    )
    return tuning.build(archive=archive, strategy=strategy, summary_model=summary_model)
