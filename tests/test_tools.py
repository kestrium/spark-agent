import sys
import time
from pathlib import Path

import pytest
from pydantic_ai import ModelRetry

from spark.config import Limits
from spark.tools import Workspace


@pytest.fixture
def space(tmp_path: Path) -> Workspace:
    root = tmp_path / "work"
    (root / "pkg").mkdir(parents=True)
    (root / "pkg" / "a.py").write_text("one\nTwo\nthree\n")
    (root / "notes.md").write_text("two\n")
    (root / "node_modules").mkdir()
    (root / "node_modules" / "junk.py").write_text("two\n")
    (tmp_path / "secret.txt").write_text("two\n")
    return Workspace(root, Limits(shell_timeout=2, output_chars=200))


def test_list_skips_dependency_folders(space: Workspace):
    assert space.list_files() == "notes.md\npkg/a.py"
    assert space.list_files(glob="*.py") == "pkg/a.py"


def test_read_numbers_lines(space: Workspace):
    assert space.read_file("pkg/a.py", start_line=2, max_lines=1) == "2\tTwo"


def test_grep_ignores_case(space: Workspace):
    assert space.grep("two") == "notes.md:1: two\npkg/a.py:2: Two"
    assert space.grep("two", max_results=1).count("\n") == 0


@pytest.mark.parametrize("path", ["../secret.txt", "pkg/../../secret.txt"])
def test_paths_cannot_leave_the_workspace(space: Workspace, path: str):
    absolute = str(space.root.parent / "secret.txt")
    for attempt in (path, absolute):
        with pytest.raises(ModelRetry, match="outside"):
            space.read_file(attempt)
        with pytest.raises(ModelRetry, match="outside"):
            space.edit_file(attempt, "two", "three")
        with pytest.raises(ModelRetry, match="outside"):
            space.delete_file(attempt)


def test_links_cannot_leave_the_workspace(space: Workspace):
    try:
        (space.root / "link.txt").symlink_to(space.root.parent / "secret.txt")
    except OSError:
        pytest.skip("this account cannot create links")
    with pytest.raises(ModelRetry, match="outside"):
        space.read_file("link.txt")
    assert "link.txt" not in space.grep("two")


def test_edit_needs_exactly_one_match(space: Workspace):
    (space.root / "twice.txt").write_text("a a")
    with pytest.raises(ModelRetry, match="2 times"):
        space.edit_file("twice.txt", "a", "b")
    with pytest.raises(ModelRetry, match="0 times"):
        space.edit_file("twice.txt", "z", "b")


def test_edit_keeps_line_endings(space: Workspace):
    (space.root / "crlf.txt").write_bytes(b"one\r\ntwo\r\n")
    space.edit_file("crlf.txt", "two", "2")
    assert (space.root / "crlf.txt").read_bytes() == b"one\r\n2\r\n"


def test_create_never_overwrites(space: Workspace):
    space.edit_file("new/file.txt", "", "hello")
    assert (space.root / "new/file.txt").read_text() == "hello"
    with pytest.raises(ModelRetry, match="already exists"):
        space.edit_file("new/file.txt", "", "bye")


async def test_shell_reports_exit_code_and_clips_output(space: Workspace):
    result = await space.shell(f'"{sys.executable}" -c "print(\'x\' * 500); raise SystemExit(3)"')
    assert result.startswith("exit code 3")
    assert "[cut" in result


async def test_shell_timeout_kills_what_the_shell_started(space: Workspace):
    script = space.root / "slow.py"
    script.write_text("import pathlib, time\ntime.sleep(4)\npathlib.Path('finished').write_text('x')\n")
    started = time.monotonic()
    assert "stopped after 2 seconds" in await space.shell(f'"{sys.executable}" slow.py')
    assert time.monotonic() - started < 4
    time.sleep(max(0, 5 - (time.monotonic() - started)))  # noqa: ASYNC251
    assert not (space.root / "finished").exists()
