# Pydantic AI Harness and Pax catalog

Checked December 21, 2026. The latest stable PyPI wheels were [pydantic-ai-harness 0.83.0](https://pypi.org/project/pydantic-ai-harness/0.83.0/), [pydantic-ai-pax 0.83.0](https://pypi.org/project/pydantic-ai-pax/0.83.0/) and [pydantic-ai-slim 2.83.0](https://pypi.org/project/pydantic-ai-slim/2.83.0/). The Harness exports and Pax plugin declarations match the [v2.83.0 source](https://github.com/pydantic/pydantic-ai/tree/v2.83.0/src). Names below exclude deprecated aliases.

## What to reuse first

| Need | What already works | What the application still owns |
| --- | --- | --- |
| Context management | Use [ToolOutputLimits](https://pydantic.dev/docs/ai/harness/tool-output-limits/) to save large results when tools return. Use [WorkLog](https://pydantic.dev/docs/ai/harness/work-log/) to recover earlier results of any size. It records results before reduction and model replies, but not user prompts. | Use [this project's strategies](../pkgs/context-management/README.md) when you want to replace older results with direct references, preserve dialogue while shortening whole tool exchanges, or expand summaries back to their sources. Save the conversation separately. |
| Multiplayer | Use [Peers](https://pydantic.dev/docs/ai/harness/peers/) for independent agent sessions. Use `SubAgents` when a parent assigns work and collects reports. Use a shared `ConversationStore` for saved chat history. | For several people in one room, authenticate participants, enforce membership and approval rights, order turns and distribute updates. A stale save raises `ConversationConflict`. It does not merge simultaneous turns. |
| Persistent goals | Use [Goal](https://pydantic.dev/docs/ai/harness/goal/) to check a final answer. Without `verify` it only supplies instructions. A failed check consumes output retries in that run. Use `Planning` to persist tasks and `Timers` for reminders while the host is running. | Save the objective and who can change it. Record progress, pause or cancel work, and arrange the next run after a restart. Use durable execution if the job must survive worker failure. A plan is enough if you only need a checklist. |

## Stores and interfaces

Use the smallest interface that fits the data. Import stores from the linked modules, not from the Harness package root. In memory implementations lose their data on restart.

| Interface | Implementations and use |
| --- | --- |
| Core [ConversationStore](https://pydantic.dev/docs/ai/core-concepts/persistence/#using-a-conversation-store) | Core provides `InMemoryConversationStore`. Harness adds [SqliteConversationStore, PostgresConversationStore, MongoConversationStore](https://github.com/pydantic/pydantic-ai/tree/v2.83.0/src/pydantic_ai_harness/pydantic_ai_harness/conversation_store). Save and fork conversations with revision checks. Scope access to the authorized owner or room. |
| [StepStore](https://pydantic.dev/docs/ai/harness/step-persistence/) | `InMemoryStepStore`, `FileStepStore`, `SqliteStepStore`, `PostgresStepStore`, `MongoStepStore`. Use `StepPersistence` for run checkpoints and recovery. A checkpoint is not a permanent copy of every original result. |
| [HistorySource, SearchableHistorySource](https://pydantic.dev/docs/ai/harness/conversation-search/) | Use `ConversationStoreHistorySource` for saved chats, `SnapshotHistorySource` for saved steps or `SqliteIndexedHistorySource` for indexed search. `ConversationSearch` returns ranked excerpts. It writes nothing. |
| [WorkLogStore](https://pydantic.dev/docs/ai/harness/work-log/) | `InMemoryWorkLogStore`, `FileWorkLogStore`, `WorkspaceWorkLogStore`. Reuse the append and range read interface for a numbered record of work. The model can call `search_work_log` and `read_work_log` after compaction. |
| [OverflowStore](https://pydantic.dev/docs/ai/harness/tool-output-limits/) | `WorkspaceOverflowStore`, `LocalFileOverflowStore`. Use `Spill` for bytes retrieved by handle through `read_tool_result` and `grep_tool_result` or workspace file tools. Implement `write` and `read` for another backend. This interface has no search index or summary relationships. |
| [MediaStore](https://github.com/pydantic/pydantic-ai/tree/v2.83.0/src/pydantic_ai_harness/pydantic_ai_harness/media) | `FileMediaStore`, `SqliteMediaStore`, `PostgresMediaStore`, `MongoMediaStore`, `S3MediaStore`. Use these for binary attachments rather than text history. |
| [MemoryStore](https://pydantic.dev/docs/ai/harness/memory/) | `InMemoryMemoryStore`, `FileMemoryStore`, `SqliteMemoryStore`, `PostgresMemoryStore`, `PixeltableMemoryStore`. Use version checks and operation receipts for editable notes or one goal document per path. Keep authoritative state outside model writable notes. `MetadataMemoryStore`, `ChildListingMemoryStore` and `SearchableMemoryStore` add optional operations. |
| [PlanStore](https://pydantic.dev/docs/ai/harness/planning/) | `InMemoryPlanStore`, `SqlitePlanStore`, `PostgresPlanStore`, `RedisPlanStore`. Reuse ordered tasks, status, parent links and dependencies. The interface has no atomic operation to claim a task for a worker. |
| [PeerInbox, PeerConnection](https://pydantic.dev/docs/ai/harness/peers/) | `InMemoryPeerNetwork` connects agents in one process. `LocalPeerInbox` can save pending messages to a file, but cannot coordinate writers across processes. Supply a transport and inbox for distributed delivery. The host decides when to wake idle agents. |
| [SpendStore, BatchSpendStore](https://github.com/pydantic/pydantic-ai/tree/v2.83.0/src/pydantic_ai_harness/pydantic_ai_harness/spend_limits) | `InMemorySpendStore`, `PostgresSpendStore`, `RedisSpendStore`. Use these for shared spending records, not task status. |

For ordinary recall, try `WorkLog` before building another archive. [Compaction receipts](https://github.com/pydantic/pydantic-ai/tree/v2.83.0/src/pydantic_ai_harness/pydantic_ai_harness/compaction#compaction-receipts) can point to a saved run through `TranscriptHandleProvider`. A run ID does not identify an individual archived result.

## Harness capabilities

These are the public agent capabilities in the [wheel exports](https://github.com/pydantic/pydantic-ai/blob/v2.83.0/src/pydantic_ai_harness/pydantic_ai_harness/__init__.py). See the [Harness guide](https://pydantic.dev/docs/ai/harness/) for optional dependencies. Core supplies `NativeCompaction`, `LocalWorkspace` and provider tools such as `WebSearch` separately.

| Purpose | Names |
| --- | --- |
| Reduce history | `SlidingWindowCompaction`, `SummarizingCompaction`, `InContextCompaction`, `RelevanceCompaction`, `ResetCompaction`, `TieredCompaction`, `FallbackCompaction`, `CompactOnRequest` |
| Reduce tool output and repeated content | `ToolOutputLimits`, `ClearToolResults`, `PruneToolResults`, `DeduplicateFileReads`, `ClampOversizedMessages` |
| Track context and changes | `ReportContextUsage`, `WarnNearLimits`, `WarnOnCacheBusts`, `LabelCrossModelHistory`, `ReportStaleFiles`, `RestateChangedInstructions`, `SystemReminders`, `AnnounceCurrentTime`, `AnnounceWorkingDirectory` |
| Recall and instructions | `WorkLog`, `ConversationSearch`, `Memory`, `Skills`, `RepoContext`, `PydanticAIDocs`, `ManagedPrompt` |
| Goals and coordination | `Goal`, `Planning`, `PlanMode`, `PlanModeGuard`, `Peers`, `SubAgents`, `DelegatedTask`, `DelegationReports`, `DynamicWorkflow`, `BackgroundTools`, `Timers`, `AskUser` |
| Coding and tools | `Coder`, `BenchmarkInstructions`, `FileSystem`, `Shell`, `ShellJobReports`, `CodeMode`, `IPythonCodeMode`, `ToolBridge`, `SmartSearch`, `ConvertFiles`, `LocalStack`, `Macroscope`, `CapabilityCreation` |
| Models and output | `Advisor`, `AdaptiveReasoning`, `ModelRouter`, `DynamicOutput`, `RefineOutput`, `RepairToolArguments`, `ReportToolErrors`, `RequireVerification`, `TrajectoryJudge` |
| Permissions and safety | `Permissions`, `DenyUnanswered`, `ApprovalReviewer`, `ToolCallJudge`, `PromptInjectionDefender`, `InputGuardrail`, `OutputGuardrail`, `StreamGuardrail`, `ToolGuardrail` |
| Run limits | `DetectLoops`, `SpendLimits`, `ToolBudgets`, `ReportRemainingBudget`, `WrapUpAtLimits` |
| Research and browser control | `Researcher`, `ExaSearch`, `ExaAgent`, `FirecrawlSearch`, `KeenableSearch`, `YouSearch`, `YouResearch`, `BrowserUse`, `CDPBrowser`, `PlaywrightBrowser`, `ComputerUse` |
| Services and data | `DayAI`, `GitHub`, `GoogleWorkspace`, `Grain`, `Linear`, `LogfireMCP`, `Notion`, `Ordinal`, `Pixeltable`, `PostHog`, `Pylon`, `Slack`, `StackOne` |
| Workspaces and isolation | `SSHWorkspace`, `BubblewrappedWorkspace`, `DockerContainer`, `SmolSandbox`, `BoxLiteSandbox`, `KubernetesSandbox`, `OpenSandbox`, `Agent37Sandbox`, `BedrockAgentCoreSandbox`, `BoxdSandbox`, `DaytonaSandbox`, `E2BSandbox`, `ModalSandbox`, `RenderSandbox`, `SpritesSandbox` |
| Checkpoints and execution | `StepPersistence`, `AbsurdDurability`, `AWSLambdaDurability`, `AzureDurableTaskDurability`, `DBOSDurability`, `PGTaskDurability`, `PrefectDurability`, `RenderWorkflows`, `TemporalDurability` |

Supporting APIs include `ArtifactScanner`, `BubblewrapWorkspace`, `SubAgent`, `DelegationTasks`, `TimerRegistry` and the experimental ACP server `run_acp_stdio`. These are not separate Pax plugins.

## Official Pax plugins

The [Pax registry](https://github.com/pydantic/pydantic-ai/blob/v2.83.0/src/pydantic_ai_pax/pydantic_ai_pax/config/builtins.py) declares 43 plugin IDs. These are the defaults for the stock CLI before user settings. Some plugins need credentials or a compatible terminal. `pax --minimal` loads only `coder`, `ask_user` and `persistence`.

| Group | Enabled by default | Disabled by default |
| --- | --- | --- |
| History and instructions | `compaction`, `persistence`, `repo_context`, `current_time`, `label_cross_model_history` | `memory` |
| Coding and decisions | `coder`, `ask_user`, `refinement`, `system_one`, `detect_loops`, `timers` | `advisor`, `planning`, `spend_limits` |
| Shell and extensions | `diffs`, `hooks`, `mcp`, `plugin_loading`, `observability`, `notifications`, `terminal_status`, `herdr` | `aoe` |
| Workspaces and web interface | `workspace` | `worktrees`, `web` |
| Research | None | `browser`, `cdp_browser`, `web_search`, `macroscope`, `pydantic_ai_docs` |
| Services | None | `day_ai`, `github`, `google_workspace`, `grain`, `linear`, `logfire_mcp`, `notion`, `ordinal`, `posthog`, `pylon`, `slack` |

* [Compaction](https://github.com/pydantic/pydantic-ai/blob/v2.83.0/src/pydantic_ai_pax/docs/reference.md#compacting-the-conversation) tries native compaction where supported, then summarization, then a sliding window. `coder` also clears old results and searches saved steps, including eligible earlier sessions in the same repository. Check both settings before comparing a replacement. The `reset` strategy uses `WorkLog`.
* [Session messaging](https://github.com/pydantic/pydantic-ai/blob/v2.83.0/src/pydantic_ai_pax/docs/reference.md#sessions) already lets a local Unix process send a peer message with `pax sessions send`. It can wake an idle session but cannot grant approval. Unread messages can be lost on session changes. `web` can coordinate workspace sessions. Neither is a shared room permission system.
* [Planning](https://github.com/pydantic/pydantic-ai/blob/v2.83.0/src/pydantic_ai_pax/pydantic_ai_pax/builtin_plugins/planning.py) uses `SqlitePlanStore` per saved conversation. Pax cancels timers on resume. Neither `goal` nor `peers` is a registered plugin ID. Use the [plugin API](https://github.com/pydantic/pydantic-ai/blob/v2.83.0/src/pydantic_ai_pax/docs/writing-plugins.md) for additional commands and session behavior.

## Related projects

These are alternatives or design references, not bundled Pax plugins. The linked GitHub repositories each had more than 4,000 stars when checked. Stars measure repository interest, not package usage or compatibility.

| Release | What to compare |
| --- | --- |
| [lossless-claw 1.3.0](https://www.npmjs.com/package/@martian-engineering/lossless-claw/v/1.3.0) | [OpenClaw plugin](https://github.com/Martian-Engineering/lossless-claw) for linked summaries and retrieval of original messages. Compare it with expandable context summaries. |
| [deepagents 0.7.54](https://pypi.org/project/deepagents/0.7.54/) | [Deep Agents](https://github.com/langchain-ai/deepagents) combines planning and delegation with `StoreBackend` and `CompositeBackend` for persistent files. |
| [langgraph 1.3.5](https://pypi.org/project/langgraph/1.3.5/) | [LangGraph](https://github.com/langchain-ai/langgraph) separates thread checkpoints from storage across threads. Compare `StateGraph` and interrupts for goals that wait for approval and resume. |
| [openai-agents 0.28.0](https://pypi.org/project/openai-agents/0.28.0/) | [OpenAI Agents SDK](https://github.com/openai/openai-agents-python) offers `Session`, `SQLiteSession` and `OpenAIResponsesCompactionSession` for history and provider compaction. |
| [mem0ai 2.2.1](https://pypi.org/project/mem0ai/2.2.1/) | [Mem0](https://github.com/mem0ai/mem0) offers `Memory` and `AsyncMemory` for finding facts across sessions. Keep original tool results separately. |

For a direct Harness extension, [pydantic-ai-memory-store 0.2.1](https://pypi.org/project/pydantic-ai-memory-store/0.2.1/) supplies `RedisMemoryStore` for versioned notes. This is a third party backend, separate from the repository comparison above.
