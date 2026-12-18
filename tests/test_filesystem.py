import asyncio
import stat
from pathlib import Path
from unittest.mock import patch

import pytest

from pydantic_ai_continual_context.archive import (
    PAGE_SIZE,
    ArchiveEntry,
    Page,
    Scope,
    reference,
)
from pydantic_ai_continual_context.filesystem import FileArchive

pytestmark = pytest.mark.asyncio


async def test_concurrent_replay_and_paging(tmp_path: Path) -> None:
    root = tmp_path / "private"
    archive = FileArchive(root)
    scope = Scope("../chat/\0λ", "../../user")
    text = "λ" * (PAGE_SIZE - 1) + "\r\n\0𐐀"
    ref = reference(text)
    outputs = (ArchiveEntry(text=text), ArchiveEntry(text=""))
    async with asyncio.TaskGroup() as group:
        for _ in range(16):
            group.create_task(FileArchive(root).save(scope, outputs))
    (directory,) = root.iterdir()
    assert {p.name for p in directory.iterdir()} == {ref, reference("")}
    assert stat.S_IMODE(directory.stat().st_mode) == 0o700
    assert stat.S_IMODE((directory / ref).stat().st_mode) == 0o600
    assert await archive.read(scope, ref) == Page(text[:PAGE_SIZE], 1)
    assert await archive.read(scope, ref, 1) == Page(text[PAGE_SIZE:], None)
    assert await archive.read(scope, reference("")) == Page("", None)
    assert await archive.read(scope, reference(""), 1) is None
    for page in (-1, 2, 10**50):
        assert await archive.read(scope, ref, page) is None
    await archive.delete(scope)
    await archive.delete(scope)
    assert not directory.exists()


async def test_scoped_deletion_and_unsafe_references(tmp_path: Path) -> None:
    archive = FileArchive(tmp_path)
    owner = Scope("a/b")
    entry = ArchiveEntry(text="same")
    ref = entry.ref
    await archive.save(owner, [entry])
    (directory,) = tmp_path.iterdir()
    for other in (Scope("a/b", ""), Scope("a/b", "anonymous"), Scope("b", "a")):
        assert await archive.read(other, ref) is None
        await archive.save(other, [entry])
        assert await archive.read(other, str(directory / ref)) is None
        assert await archive.read(other, f"../{directory.name}/{ref}") is None
        await archive.delete(other)
        assert await archive.read(owner, ref) == Page("same", None)
    (directory / "unrelated").touch()
    await archive.delete(owner)
    assert (directory / "unrelated").exists()
    assert await archive.read(owner, ref) is None


async def test_failed_publish_leaves_no_output(tmp_path: Path) -> None:
    archive = FileArchive(tmp_path)
    scope = Scope("chat")
    with patch("os.link", side_effect=PermissionError), pytest.raises(PermissionError):
        await archive.save(scope, [ArchiveEntry(text="valid")])
    assert not list(tmp_path.glob("*/*"))


async def test_corruption_and_symlinks_fail_closed(tmp_path: Path) -> None:
    archive = FileArchive(tmp_path / "archive")
    scope = Scope("chat")
    entry = ArchiveEntry(text="original")
    ref = entry.ref
    await archive.save(scope, [entry])
    (directory,) = archive.root.iterdir()
    dest = directory / ref
    dest.write_bytes(b"corrupt")
    with pytest.raises(OSError, match="reference"):
        await archive.save(scope, [entry])
    with pytest.raises(OSError, match="reference"):
        await archive.read(scope, ref)
    external = tmp_path / ref
    dest.rename(external)
    dest.symlink_to(external)
    with pytest.raises(OSError, match="symbolic"):
        await archive.read(scope, ref)
    await archive.delete(scope)
    directory.symlink_to(tmp_path, target_is_directory=True)
    with pytest.raises(OSError, match="symbolic"):
        await archive.delete(scope)
    with pytest.raises(OSError, match="symbolic"):
        await archive.save(scope, [entry])
    assert external.read_bytes() == b"corrupt"
