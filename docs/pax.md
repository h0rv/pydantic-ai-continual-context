# Continual context for Pax

Use this plugin in ordinary Pax sessions. The separate web orchestrator keeps its own sliding window. In Pax 0.82.0 it uses the built-in defaults while `compaction` is off. It does not use the strategy you select here.

## Install

From this project's root, start Pax with the package installed in the same environment:

```sh
uv run --extra pax pax
```

For a separate installation, run `uv tool install --python 3.15 --with . 'pydantic-ai-pax==0.82.0'` from the project root instead. If you already use a different Pax installation, make sure it can import `pydantic_ai_continual_context.pax` before using the saved settings there.

In the Pax prompt, enter:

```text
/plugins disable compaction
/plugins add continual_context pydantic_ai_continual_context.pax
/plugins list
```

Check that `continual_context` is loaded and `compaction` is disabled. Disabling the built-in keeps its saved settings. If you enable it again, `continual_context` steps aside on the next run so the two strategies never run together.

## Choose a strategy

Open `/plugins configure continual_context`. Changes apply when you close the menu. You can also specify settings when you first add the plugin:

```text
/plugins add continual_context pydantic_ai_continual_context.pax '{"strategy":"transparent","threshold_tokens":24000,"keep_turns":2}'
```

The default threshold is 32,000 tokens. Choose a value below 70% of your model's context window. Pax's `coder` plugin independently clears old tool results at 70%. It has no separate switch for that behavior in Pax 0.82.0. If the conversation reaches that point, `coder` can still clear results before they are archived. The threshold is a trigger, not a hard limit.

| Strategy | What happens |
| --- | --- |
| `recoverable` (default) | Keep the last `keep_pairs` tool results (3 by default). Replace older results with references the agent can read with `context_read`. |
| `transparent` | Keep dialogue and replace older tool exchanges with short descriptions and references. Keep `keep_turns` recent turns intact (2 by default). |
| `lcm` | Summarize older turns in groups and keep the source text in the archive. Set `summary_model` to a Pydantic AI model name **before** selecting `lcm`. The provider receives conversation content and may charge for these calls. |
| `native` | Drop older messages with the harness sliding window. Target half the threshold. This mode does not archive discarded messages or offer `context_read`. |

`min_clear_tokens` defaults to 1,024 for `recoverable` and `transparent`. LCM uses `keep_turns`, `leaf_tokens` (4,000 by default) and `fanout` (4 summaries per group by default). Do not put credentials in plugin settings. Pax saves them as plain text.

## Storage and removal

The plugin keeps an unencrypted SQLite archive beside the Pax settings database. The default path is `~/.config/pydantic-ai-pax/config.db.continual-context.sqlite3`. A custom settings database gets the same `.continual-context.sqlite3` suffix. Protect this file like your conversation history. References belong to one conversation. A fork cannot read its parent's archive.

When Pax reports a conversation deletion or ID reuse while the plugin is loaded, the plugin removes that conversation's entries. Removing the plugin does not delete the archive. If you delete the archive yourself, saved references stop working.

The built-in `/compact` and `/auto-compact` commands are unavailable while `compaction` is disabled. To switch back, run `/plugins remove continual_context` and then `/plugins enable compaction` in Pax before uninstalling the Python package.
