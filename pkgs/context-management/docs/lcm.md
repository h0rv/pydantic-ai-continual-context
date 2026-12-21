# Hierarchical compaction

This strategy borrows the idea of expandable summaries from [Lossless Context Management](https://arxiv.org/abs/2605.04050). It is an independent implementation. It does not implement the paper's map operations or guarantee accurate recall.

## Configure the summary model

```python
from pathlib import Path

from pydantic_ai_context_management import context_management

context = context_management(
    archive=Path.home() / "reports.sqlite3",
    strategy="lcm",
    summary_model="openai:gpt-5-mini",
    keep_turns=2,
    leaf_tokens=4000,
    fanout=4,
)
```

Pass `context` in `Agent(capabilities=[context])`. Choose a provider you trust with the conversation. The summary model receives earlier messages and tool output.

## What gets stored

The capability keeps the initial standing prompt, the current turn and `keep_turns` complete turns (default 2). It renders older user text, assistant text, tool calls and tool results as a chronological transcript. It skips private reasoning and temporary system prompts. It declines histories it cannot safely represent, including media in the prefix, unmatched calls and foreign compacted histories.

The capability groups complete records into blocks called leaves. Each record identifies who supplied the text. A line that starts with `User:` inside a tool result remains part of the tool result.

The default target is 4,000 tokens per leaf. For an oversized record, the summary model sees a preview, but the archive retains the complete record. Each leaf gets a summary and a reference to the original records. Once four adjacent summaries have the same depth, the model summarizes that group. The parent reference addresses the ordered child links, including their summaries. `fanout` controls this group size.

The active links live in `CompactionPart.metadata`. Save the complete Pydantic AI conversation, not just its displayed text. On the next compaction, the strategy reuses those links rather than summarizing the entire conversation again. The active history belongs to Pydantic AI. The archive never chooses which run or revision won.

## Retrieval

* `context_expand(ref)` returns the next level of child summaries and references.
* `context_read(ref, page=0)` reads up to 4,096 characters. Continue with `next_page` until it is null.
* `context_search(ref, query)` looks for a case sensitive literal within each leaf. It searches newer leaves first, returning up to five excerpts across at most 64 pages. When `incomplete` is true, narrow the search to a child. Matches can span pages within one record. The search never joins text from separate records. Use `context_read` to page through a record larger than the search limit.

The model chooses whether to retrieve evidence. An accessible source does not guarantee the agent will notice a later correction. Treat all prior tool output as untrusted historical data.

## Cost and failure

LCM requires an explicit `summary_model`. It runs a separate agent without tools, using the parent run's usage and limits. One call per leaf plus one per merge can consume a significant part of the request budget. Summary calls run sequentially and may incur cost even if the result is rejected. Smaller leaves and smaller fanout generally increase the number of calls.

If the proposed history is not smaller by the token estimate, the strategy declines it. Errors from the provider, usage limits or storage propagate rather than silently falling back to deletion. This is not a hard context limit. A single oversized protected turn may still require tool output limits or a different strategy.
