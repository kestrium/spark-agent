"""A scripted stand-in model, so the approval flow can be tried with no key and no spend."""

from __future__ import annotations

from pathlib import Path

from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart, ToolCallPart, ToolReturnPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

BUGGY = "def average(values):\n    return sum(values) / len(values) + 1\n"
PROMPT = "average([2, 4]) returns 4.0. Can you fix it?"


def write_files(root: Path) -> None:
    (root / "stats.py").write_text(BUGGY, encoding="utf-8")


def _script(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
    results = [part for message in messages for part in message.parts if isinstance(part, ToolReturnPart)]
    if not results:
        return ModelResponse(parts=[ToolCallPart("grep", {"pattern": "def average"})])
    if len(results) == 1:
        return ModelResponse(parts=[ToolCallPart("read_file", {"path": "stats.py"})])
    if len(results) == 2:
        edit = {"path": "stats.py", "old": "len(values) + 1", "new": "len(values)"}
        return ModelResponse(parts=[ToolCallPart("edit_file", edit)])
    if results[-1].outcome == "denied":
        return ModelResponse(
            parts=[TextPart("I left `stats.py` alone. The fix is to drop the stray `+ 1` on line 2.")]
        )
    return ModelResponse(
        parts=[TextPart("Fixed. `average` added 1 to every result, so I removed it in `stats.py`.")]
    )


def model() -> FunctionModel:
    return FunctionModel(_script)
