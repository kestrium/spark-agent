"""The six built-in tools. File tools cannot leave the workspace folder."""

from __future__ import annotations

import asyncio
import contextlib
import os
import re
import signal
import subprocess
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic_ai import ModelRetry

from .config import Limits, Permission

SKIP_DIRS = {".git", ".venv", "node_modules", "__pycache__", "dist", "build"}


@dataclass(frozen=True)
class ToolSpec:
    run: Callable[..., Any]
    default: Permission

    @property
    def name(self) -> str:
        return self.run.__name__


class Workspace:
    def __init__(self, root: Path, limits: Limits) -> None:
        self.root = root.resolve()
        self.limits = limits

    def resolve(self, path: str) -> Path:
        """Turn a model supplied path into a real one, refusing anything outside the workspace."""
        target = (self.root / path).resolve()
        if not target.is_relative_to(self.root):
            raise ModelRetry(f"{path} is outside the workspace")
        return target

    def _file(self, path: str) -> Path:
        target = self.resolve(path)
        if not target.is_file():
            raise ModelRetry(f"{path} is not a file")
        return target

    def _clip(self, text: str) -> str:
        limit = self.limits.output_chars
        return text if len(text) <= limit else f"{text[:limit]}\n[cut {len(text) - limit} characters]"

    def _walk(self, start: Path) -> Iterator[Path]:
        for folder, dirs, files in os.walk(start):
            dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
            for name in sorted(files):
                file = Path(folder, name)
                # A link can point outside the workspace, so check where each file really lives.
                if file.resolve().is_relative_to(self.root):
                    yield file

    def list_files(self, path: str = ".", glob: str = "*") -> str:
        """List files under a folder, recursively. The glob matches file names, for example *.py."""
        start = self.resolve(path)
        if not start.is_dir():
            raise ModelRetry(f"{path} is not a folder")
        found = [f.relative_to(self.root).as_posix() for f in self._walk(start) if f.match(glob)]
        return self._clip("\n".join(found)) or "(no files)"

    def read_file(self, path: str, start_line: int = 1, max_lines: int = 400) -> str:
        """Read a text file with line numbers."""
        lines = self._file(path).read_text(encoding="utf-8", errors="replace").splitlines()
        first = max(start_line, 1)
        shown = lines[first - 1 : first - 1 + max(max_lines, 1)]
        return self._clip("\n".join(f"{n}\t{line}" for n, line in enumerate(shown, first))) or "(empty)"

    def grep(self, pattern: str, path: str = ".", glob: str = "*", max_results: int = 50) -> str:
        """Search file contents with a regular expression, ignoring case."""
        try:
            regex = re.compile(pattern, re.IGNORECASE)
        except re.error as error:
            raise ModelRetry(f"bad pattern: {error}") from error
        start = self.resolve(path)
        hits: list[str] = []
        for file in [start] if start.is_file() else self._walk(start):
            if not file.match(glob):
                continue
            text = file.read_text(encoding="utf-8", errors="replace")
            for number, line in enumerate(text.splitlines(), 1):
                if regex.search(line):
                    hits.append(f"{file.relative_to(self.root).as_posix()}:{number}: {line.strip()}")
                    if len(hits) >= max_results:
                        return self._clip("\n".join(hits))
        return self._clip("\n".join(hits)) or "(no matches)"

    def edit_file(self, path: str, old: str, new: str) -> str:
        """Replace one exact piece of text. Leave old empty to create a new file."""
        target = self.resolve(path)
        if not old:
            if target.exists():
                raise ModelRetry(f"{path} already exists, so say which text to replace")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(new, encoding="utf-8", newline="")
            return f"created {path}"
        with self._file(path).open(encoding="utf-8", newline="") as handle:
            text = handle.read()
        if (count := text.count(old)) != 1:
            raise ModelRetry(f"old text appears {count} times in {path}, it must appear exactly once")
        target.write_text(text.replace(old, new), encoding="utf-8", newline="")
        return f"edited {path}"

    def delete_file(self, path: str) -> str:
        """Delete one file."""
        self._file(path).unlink()
        return f"deleted {path}"

    async def shell(self, command: str) -> str:
        """Run a shell command in the workspace folder and return its output."""
        new_group: dict[str, Any] = {} if os.name == "nt" else {"start_new_session": True}
        process = await asyncio.create_subprocess_shell(
            command,
            cwd=self.root,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            **new_group,
        )
        try:
            output, _ = await asyncio.wait_for(process.communicate(), self.limits.shell_timeout)
        except TimeoutError:
            return f"stopped after {self.limits.shell_timeout:g} seconds"
        finally:
            if process.returncode is None:
                await asyncio.shield(_kill_tree(process))
        text = output.decode("utf-8", errors="replace").strip()
        return self._clip(f"exit code {process.returncode}\n{text}")

    def tools(self) -> list[ToolSpec]:
        return [
            ToolSpec(self.list_files, "allow"),
            ToolSpec(self.read_file, "allow"),
            ToolSpec(self.grep, "allow"),
            ToolSpec(self.edit_file, "ask"),
            ToolSpec(self.shell, "ask"),
            ToolSpec(self.delete_file, "deny"),
        ]


async def _kill_tree(process: asyncio.subprocess.Process) -> None:
    """Killing only the shell would leave whatever it started still running."""
    if os.name == "nt":
        await asyncio.to_thread(
            subprocess.run, ["taskkill", "/T", "/F", "/PID", str(process.pid)], capture_output=True
        )
    else:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)
    await process.wait()
