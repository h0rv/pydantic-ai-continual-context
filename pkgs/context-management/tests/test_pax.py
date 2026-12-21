"""Exercise Pax's saved declarations and ordinary sessions offline."""

from collections.abc import AsyncIterator
from pathlib import Path

import pytest
import pytest_asyncio

pytest.importorskip("pydantic_ai_pax")

from pydantic_ai import Agent
from pydantic_ai.capabilities import LocalWorkspace
from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.models.test import TestModel as OfflineModel
from pydantic_ai_pax.app import DEFAULT_PLUGINS, create_stock_agent
from pydantic_ai_pax.builtin_plugins.compaction import (
    CompactionSettings,
    configured_settings,
)
from pydantic_ai_pax.commands import Commands
from pydantic_ai_pax.config.settings_store import SettingsStore
from pydantic_ai_pax.plugins import ConversationDeleted, SessionStart
from pydantic_ai_pax.plugins.loader import SessionPlugins
from pydantic_ai_pax.plugins.menus import SettingsMenu
from pydantic_ai_pax.runtime.session import Session
from rich.console import Console

from pydantic_ai_context_management.archive import Scope, SQLiteArchive, reference
from pydantic_ai_context_management.config import Strategy

MODULE = "pydantic_ai_context_management.pax"
OUTPUT = "receipt 1274\n" * 800
pytestmark = pytest.mark.asyncio


def history() -> list[ModelMessage]:
    return [
        ModelRequest(parts=[UserPromptPart("Submit once")]),
        ModelResponse(parts=[ToolCallPart("submit", "{}", "id")]),
        ModelRequest(parts=[ToolReturnPart("submit", OUTPUT, "id")]),
        ModelResponse(parts=[TextPart("Submitted")]),
    ]


@pytest_asyncio.fixture
async def plugins(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[SessionPlugins[None]]:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))

    def session() -> SessionPlugins[None]:
        return SessionPlugins[None](
            store=SettingsStore(tmp_path / "config.db"),
            console=Console(force_terminal=False),
            commands=Commands(),
            session_start=lambda: SessionStart(agent=Agent(OfflineModel())),
            builtin=[p for p in DEFAULT_PLUGINS if p.id in {"compaction", "coder"}],
            workspace=lambda: tmp_path,
        )

    loader = session()
    try:
        await loader.load_all()
        await loader.save_settings(
            "compaction", CompactionSettings(threshold_tokens=45_000)
        )
        await loader.command(["disable", "compaction"])
        await loader.command(
            [
                "add",
                "context_management",
                MODULE,
                '{"threshold_tokens":500,"keep_pairs":0,"min_clear_tokens":1}',
            ]
        )
    finally:
        await loader.close("exit")

    loader = session()
    try:
        await loader.load_all()
        assert loader.loaded_names() == {"context_management", "coder"}
        assert configured_settings(loader) == CompactionSettings()
        yield loader
    finally:
        await loader.close("exit")


async def test_session_archives_and_deletes_output(
    plugins: SessionPlugins[None], tmp_path: Path
) -> None:
    async def check(
        messages: list[ModelMessage], info: AgentInfo
    ) -> AsyncIterator[str]:
        names = [tool.name for tool in info.function_tools]
        assert names.count("context_read") == 1
        assert reference(OUTPUT) in str(messages)
        assert "receipt 1274" not in str(messages)
        yield "done"

    chat = Session(
        create_stock_agent(FunctionModel(stream_function=check)),
        deps=None,
        workspace=tmp_path,
        plugins=[LocalWorkspace(tmp_path), *plugins.run_capabilities()],
        message_history=history(),
    )
    try:
        await chat.prompt("Continue")
    finally:
        await chat.close_models()
    scope = Scope(chat.conversation_id)
    archive = SQLiteArchive(tmp_path / "config.db.continual-context.sqlite3")
    assert await archive.read(scope, reference(OUTPUT))
    await plugins.fire(ConversationDeleted(conversation_id=scope.conversation_id))
    assert await archive.read(scope, reference(OUTPUT)) is None


@pytest.mark.parametrize("strategy", ["recoverable", "transparent", "lcm", "native"])
async def test_web_defaults_and_yield_to_builtin(
    plugins: SessionPlugins[None], tmp_path: Path, strategy: Strategy
) -> None:
    async def change(menu: SettingsMenu) -> None:
        rows = menu.source.rows()
        choice = next(row for row in rows if row.key == "strategy")
        if strategy == "lcm":
            assert menu.source.problem(choice, "lcm")
            model = next(row for row in rows if row.key == "summary_model")
            menu.source.apply(model, "test")
        menu.source.apply(choice, strategy)

    await plugins.edit_settings("context_management", change)
    menu = plugins.settings_menu("context_management")
    assert menu is not None
    choice = next(row for row in menu.source.rows() if row.key == "strategy")
    assert menu.source.current(choice) == strategy
    assert configured_settings(plugins) == CompactionSettings()

    await plugins.enable("compaction")
    assert configured_settings(plugins).threshold_tokens == 45_000

    async def builtin_only(
        messages: list[ModelMessage], info: AgentInfo
    ) -> AsyncIterator[str]:
        assert all(tool.name != "context_read" for tool in info.function_tools)
        assert "receipt 1274" in str(messages)
        yield "done"

    agent = create_stock_agent(
        FunctionModel(stream_function=builtin_only)
    ).with_plugins([LocalWorkspace(tmp_path), *plugins.run_capabilities()])
    async with agent.run_stream("Continue", message_history=history()) as response:
        assert await response.get_output() == "done"
    await plugins.command(["remove", "context_management"])
    assert MODULE not in await plugins.command(["list"])
