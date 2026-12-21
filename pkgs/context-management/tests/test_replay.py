from __future__ import annotations

import sys
from pathlib import Path

import pytest
from pydantic_ai.messages import (
    ModelMessage,
    ModelMessagesTypeAdapter,
    ModelRequest,
    ModelResponse,
    TextPart,
    ToolReturnPart,
)
from pydantic_ai.models import override_allow_model_requests
from pydantic_ai.models.function import AgentInfo, FunctionModel

from pydantic_ai_context_management._tree import LEAF, RECORDS, Record
from pydantic_ai_context_management.archive import ArchiveEntry, SQLiteArchive
from pydantic_ai_context_management.replay import (
    SCOPE,
    ReplayConfig,
    ReplayReport,
    _evidence,
    _output,
    conversation,
    main,
    replay,
)


def test_offline_comparison(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "argv", ["replay"])
    with override_allow_model_requests(False):
        main()
    reports = [
        ReplayReport.model_validate_json(line)
        for line in capsys.readouterr().out.splitlines()
    ]
    assert {r.strategy for r in reports} == {
        "recoverable",
        "transparent",
        "native",
        "lcm",
    }
    baseline = reports[0].structural_checks[0].before
    assert baseline.first_output == baseline.reversal == "inline"
    for report in reports:
        assert report.continuation is None
        checks = report.structural_checks
        assert [c.turn for c in checks] == [4, 8, 12]
        assert checks[0].before == baseline
        assert checks[1].before.first_output == checks[0].after.first_output
        assert all(c.compactions and c.estimated_input_tokens_saved > 0 for c in checks)
        final = checks[-1].after
        if report.strategy == "native":
            assert final.original == "inline"
            assert final.first_output == final.reversal == "missing"
        elif report.strategy == "lcm":
            assert report.stub_summary_calls > 0
            assert report.stub_estimated_input_tokens > 0
            assert final.first_output == final.reversal == "via_ref"
        else:
            assert final.first_output == "via_ref"
            assert final.original == final.reversal == "inline"


@pytest.mark.asyncio
async def test_stored_but_unlinked_output_is_not_recall(tmp_path: Path) -> None:
    archive = SQLiteArchive(tmp_path / "archive.db")
    output = _output(1)
    await archive.save(SCOPE, [ArchiveEntry(text=output)])
    evidence = await _evidence([], archive, synthetic=True, probes=())
    assert evidence.first_output == "missing"


@pytest.mark.asyncio
async def test_inline_and_lcm_probes_stay_within_one_record(tmp_path: Path) -> None:
    archive = SQLiteArchive(tmp_path / "archive.db")
    records = [
        Record(role="assistant", text="first\nabc"),
        Record(role="assistant", text="def second"),
    ]
    probes = (records[0].text, records[1].text, "abcdef", "abc\ndef", LEAF)
    inline = ModelResponse(parts=[TextPart(record.text) for record in records])
    before = await _evidence([inline], archive, synthetic=False, probes=probes)
    assert before.probes == ["inline", "inline", "missing", "missing", "missing"]

    leaf = ArchiveEntry(text=LEAF + RECORDS.dump_json(records).decode())
    await archive.save(SCOPE, [leaf])
    handle = ModelResponse(parts=[TextPart(f"[context_read ref={leaf.ref}]")])
    after = await _evidence([handle], archive, synthetic=False, probes=probes)
    assert after.probes == ["via_ref", "via_ref", "missing", "missing", "missing"]


@pytest.mark.asyncio
async def test_plain_tool_results_match_across_pages_but_not_references(
    tmp_path: Path,
) -> None:
    archive = SQLiteArchive(tmp_path / "archive.db")
    first = ArchiveEntry(text="validation passed\n" * 360 + "abc")
    second = ArchiveEntry(text="def second")
    await archive.save(SCOPE, [first, second])
    history: list[ModelMessage] = [
        ModelRequest(
            parts=[
                ToolReturnPart("check", f'context_read(ref="{entry.ref}")', call)
                for entry, call in ((first, "one"), (second, "two"))
            ]
        )
    ]
    evidence = await _evidence(
        history,
        archive,
        synthetic=False,
        probes=(first.text, second.text, "abcdef", "abc\ndef"),
    )
    assert evidence.probes == ["via_ref", "via_ref", "missing", "missing"]


@pytest.mark.parametrize(
    "args",
    [
        ["--every", "0"],
        ["--probe", ""],
        ["--allow-network"],
        ["--strategy", "native", "--live-model", "test"],
        ["--allow-network", "--live-model", "test"],
        [
            "--history",
            "unused",
            "--strategy",
            "native",
            "--allow-network",
            "--live-model",
            "test",
        ],
    ],
)
def test_invalid_options_fail_closed(
    args: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sys, "argv", ["replay", *args])
    with pytest.raises(SystemExit) as error:
        main()
    assert error.value.code == 2


def test_exported_history_probes_are_ordered_and_private(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "messages.json"
    messages = conversation()[:12]
    messages[0] = ModelRequest.user_text_prompt("private release")
    path.write_bytes(ModelMessagesTypeAdapter.dump_json(messages))
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "replay",
            "--strategy",
            "recoverable",
            "--every",
            "2",
            "--history",
            str(path),
            "--probe",
            "R-82741",
            "--probe",
            "private release",
            "--probe",
            "absent",
        ],
    )
    with override_allow_model_requests(False):
        main()
    output = capsys.readouterr()
    assert all(
        value not in output.out + output.err
        for value in ("R-82741", "private release", "absent")
    )
    report = ReplayReport.model_validate_json(output.out)
    assert [check.turn for check in report.structural_checks] == [2, 3]
    assert report.structural_checks[0].before.probes == ["inline", "inline", "missing"]
    assert report.structural_checks[-1].after.probes == ["via_ref", "inline", "missing"]
    assert report.structural_checks[-1].after.first_output is None
    assert report.continuation is None


def test_invalid_history_does_not_echo_input(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "messages.json"
    path.write_text('["sensitive text"]')
    monkeypatch.setattr(sys, "argv", ["replay", "--history", str(path)])
    with pytest.raises(SystemExit) as error:
        main()
    assert error.value.code == 2
    output = capsys.readouterr()
    assert "sensitive text" not in output.err + output.out


@pytest.mark.asyncio
async def test_custom_settings_and_offline_guard() -> None:
    history = conversation()[:8]
    report = await replay(
        "recoverable", history=history, config=ReplayConfig(keep_pairs=2)
    )
    assert report.structural_checks[0].compactions == 0
    with pytest.raises(ValueError, match="offline"):
        await replay(
            "native",
            history=history,
            live_model=FunctionModel(lambda messages, info: ModelResponse(parts=[])),
        )


@pytest.mark.asyncio
async def test_continuation_scores_both_histories_without_recompacting() -> None:
    def answer(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        inline = any(
            isinstance(part, ToolReturnPart) and "R-82741" in part.model_response_str()
            for message in messages
            for part in message.parts
        )
        return ModelResponse(
            parts=[TextPart("maple A17 R-82741" if inline else "unknown")]
        )

    with override_allow_model_requests(False):
        report = await replay("recoverable", every=5, live_model=FunctionModel(answer))
    assert [c.turn for c in report.structural_checks] == [5, 10, 12]
    assert report.continuation is not None
    assert report.continuation.full.correct
    assert not report.continuation.compacted.correct
