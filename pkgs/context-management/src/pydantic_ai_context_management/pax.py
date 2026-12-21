"""Use context management in Pax sessions while built-in compaction is off."""

from collections.abc import Sequence
from typing import Self

from pydantic import Field, model_validator
from pydantic_ai import RunContext
from pydantic_ai.capabilities import AbstractCapability, AgentCapability
from pydantic_ai_pax.plugins import ConversationDeleted, Plugin, PluginHost
from pydantic_ai_pax.plugins.menus import (
    NOT_SET,
    FieldRow,
    ModelFieldSource,
    SettingsMenu,
)

from pydantic_ai_context_management.archive import Scope, SQLiteArchive
from pydantic_ai_context_management.config import CompactionTuning, Strategy


class ContextSettings(CompactionTuning):
    strategy: Strategy = Field(
        default="recoverable", description="How to compact history."
    )
    summary_model: str | None = Field(
        default=None,
        min_length=1,
        description="Set a Pydantic AI model name before choosing LCM.",
    )

    @model_validator(mode="after")
    def require_summary_model(self) -> Self:
        if self.strategy == "lcm" and not (self.summary_model or "").strip():
            raise ValueError("Set summary_model before selecting lcm")
        return self


class ContextManagementPlugin(Plugin[ContextSettings]):
    """Compact history with recoverable, transparent, LCM or native compaction."""

    def __init__(self, host: PluginHost[None], settings: ContextSettings) -> None:
        super().__init__(host, settings)
        if host.name != "context_management":
            raise ValueError("Install under the ID 'context_management'")
        database = host.settings_database
        if database is None:
            raise ValueError("Context management needs a Pax settings database")
        self.archive = SQLiteArchive(
            database.with_name(database.name + ".continual-context.sqlite3")
        )

    def get_capabilities(self) -> Sequence[AgentCapability[None]]:
        return (self._for_run,)

    def _for_run(self, _ctx: RunContext[None]) -> AbstractCapability[None] | None:
        # Pax can enable the built-in again without reloading this plugin.
        plugins = self.host.plugins
        if plugins is not None and any(
            row.name == "compaction" and row.status == "on" for row in plugins.listing()
        ):
            return None
        settings = self.settings
        return settings.build(
            archive=self.archive,
            strategy=settings.strategy,
            summary_model=settings.summary_model,
        )

    def settings_menu(self) -> SettingsMenu:
        rows = [
            FieldRow(
                key=key,
                label=key.replace("_", " ").capitalize(),
                description=field.description or "",
                default=NOT_SET if field.default is None else str(field.default),
                choices=("recoverable", "transparent", "lcm", "native")
                if key == "strategy"
                else (),
                allow_custom=key != "strategy",
            )
            for key, field in ContextSettings.model_fields.items()
        ]
        return SettingsMenu(
            source=ModelFieldSource(
                self.host, ContextSettings, title="Context management", rows=rows
            )
        )

    async def on_conversation_deleted(self, event: ConversationDeleted) -> None:
        if self.archive.path.exists():
            await self.archive.delete(Scope(event.conversation_id))
