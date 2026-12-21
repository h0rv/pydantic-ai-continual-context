# Replay a conversation

Run the comparison in the project environment. It uses synthetic messages, `TestModel` and a fresh temporary SQLite archive for each strategy. It makes no provider requests by default.

```sh
python -m pydantic_ai_context_management.replay
python -m pydantic_ai_context_management.replay --strategy transparent --every 3
```

Each line of standard output is one JSON report. The same 12 turns include large tool results, a receipt at the end of the first result and a change of deployment target on turn 3. By default, the replay calls `Agent.compact_history` after turns 4, 8 and 12. Each call starts from the last returned history plus new turns. The final turn always gets a checkpoint.

The replay sets `threshold_tokens=6000`, `keep_pairs=1` and `keep_turns=2`. `native` uses Harness `SlidingWindowCompaction`. `recoverable` and `transparent` archive tool results. `lcm` uses a local `FunctionModel` that always returns the same short sentence. This tests the archive and summary tree, not summary quality.

## Replay an export offline

Save a complete conversation with `ModelMessagesTypeAdapter.dump_json(messages)` from `pydantic_ai.messages`. Pass the JSON file and any literal strings you want to track.

```sh
python -m pydantic_ai_context_management.replay --history messages.json --probe 'receipt 42' --probe 'cancel release'
```

The replay counts user turns, not tool calls. `before.probes` and `after.probes` list locations in argument order. The three synthetic checks are null for exports. Reports omit message and probe text. Shell history may still record command arguments. Exports cannot be combined with either live option. The temporary archive starts empty, so references to an external archive will not resolve.

## Tune a replay

Pass a `ReplayConfig` to change compaction settings. The report includes the settings used. In an async function:

```python
from pydantic_ai_context_management.replay import ReplayConfig, replay

settings = ReplayConfig(keep_pairs=2, min_clear_tokens=512)
report = await replay("recoverable", every=3, config=settings)
print(report.model_dump_json())
```

For an export, pass `history=messages` and `probes=("receipt 42", "cancel release")`. The API rejects a live model when you supply history.

## Read the report

`structural_checks` compares the history immediately before and after each attempt. `first_output` checks the entire first result, not just its receipt. `original` and `reversal` check the exact decision sentences. `inline` means the text remains in history. `via_ref` means the replay found it by following visible references and verifying archived pages against their hashes. `missing` means neither check found it. These checks do not show whether a model will find the evidence or follow the latest instruction.

A probe must match within one visible message part or one archived record. A match can span pages of the same result. If one result ends in `abc` and another starts with `def`, neither `abcdef` nor `abc\ndef` matches, even when LCM stores both results in the same leaf.

`compactions` counts accepted compactions. `latency_ms` times the compaction call, excluding evidence checks. `estimated_input_tokens_saved` measures the change in estimated history size for one subsequent request. It is not a bill. `stub_summary_calls` and `stub_estimated_input_tokens` show the extra summarization work across checkpoints. They exclude any later retrieval costs.

## Optional continuation check

Only run this if you want to send synthetic history and any retrieved text to a configured provider. Requests may cost money. Replace `provider:model` with a model that supports tools and fits the full conversation.

```sh
python -m pydantic_ai_context_management.replay --strategy recoverable --live-model provider:model --allow-network
```

All three options are required. The same model gets one question on the full history and another independent attempt on the final compacted history. Each run allows up to eight model requests. `continuation` reports usage and whether the reply exactly matches `maple A17 R-82741` after trimming outer whitespace. This is one task with strict formatting, not a general accuracy score. LCM still uses the local stub. Without this opt in, `continuation` is null.
