from pathlib import Path

import pytest
from pydantic import ValidationError
from pydantic_ai.messages import (
    ModelMessage,
    ModelResponse,
    TextPart,
    ToolCallPart,
    UserPromptPart,
)
from pydantic_ai.models.function import AgentInfo, FunctionModel
from typer.testing import CliRunner

from spark import demo
from spark.cli import app, command
from spark.config import Config, Limits
from spark.profiles import Profile
from spark.session import Request, Session


class Person:
    def __init__(self, says: bool) -> None:
        self.says = says
        self.asked: list[Request] = []

    async def __call__(self, request: Request) -> bool:
        self.asked.append(request)
        return self.says


@pytest.fixture
def root(tmp_path: Path) -> Path:
    demo.write_files(tmp_path)
    return tmp_path


async def test_approved_edit_runs(root: Path):
    person = Person(True)
    reply = await Session(Config(), root, person, model=demo.model()).send(demo.PROMPT)
    assert "Fixed" in reply
    assert "+ 1" not in (root / "stats.py").read_text()
    assert [request.tool for request in person.asked] == ["edit_file"]
    assert person.asked[0].args["new"] == "len(values)"


async def test_denied_edit_changes_nothing(root: Path):
    reply = await Session(Config(), root, Person(False), model=demo.model()).send(demo.PROMPT)
    assert "left `stats.py` alone" in reply
    assert (root / "stats.py").read_text() == demo.BUGGY


async def test_allow_skips_the_question(root: Path):
    person = Person(False)
    config = Config(permissions={"edit_file": "allow"})
    await Session(config, root, person, model=demo.model()).send(demo.PROMPT)
    assert person.asked == []
    assert (root / "stats.py").read_text() != demo.BUGGY


async def test_denied_tool_is_hidden_and_cannot_run(root: Path):
    offered: list[str] = []

    def stubborn(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        offered.extend(tool.name for tool in info.function_tools)
        if len(messages) > 2:
            return ModelResponse(parts=[TextPart("gave up")])
        return ModelResponse(parts=[ToolCallPart("delete_file", {"path": "stats.py"})])

    person = Person(True)
    await Session(Config(), root, person, model=FunctionModel(stubborn)).send("delete it")
    assert "delete_file" not in offered
    assert person.asked == []
    assert (root / "stats.py").exists()


async def test_loop_stops_at_the_request_limit(root: Path):
    def looping(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        return ModelResponse(parts=[ToolCallPart("list_files", {})])

    session = Session(Config(limits=Limits(requests=3)), root, Person(True), model=FunctionModel(looping))
    assert (await session.send("go")).startswith("Stopped")
    assert session.usage.requests == 3


async def test_history_carries_over_until_reset(root: Path):
    def count(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        prompts = [part for m in messages for part in m.parts if isinstance(part, UserPromptPart)]
        return ModelResponse(parts=[TextPart(str(len(prompts)))])

    session = Session(Config(), root, Person(True), model=FunctionModel(count))
    assert [await session.send("a"), await session.send("b")] == ["1", "2"]
    session.reset()
    assert await session.send("c") == "1"


async def test_escape_attempt_goes_back_to_the_model(root: Path):
    seen: list[str] = []

    def escaping(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        if len(messages) == 1:
            return ModelResponse(parts=[ToolCallPart("read_file", {"path": "../../etc/passwd"})])
        seen.append(str(messages[-1].parts[0]))
        return ModelResponse(parts=[TextPart("ok")])

    await Session(Config(), root, Person(True), model=FunctionModel(escaping)).send("go")
    assert "outside the workspace" in seen[0]


def test_example_files_load(root: Path):
    examples = Path(__file__).parents[1] / "examples"
    profile = Profile.load(examples / "reviewer.toml")
    session = Session(Config.load(examples / "config.toml", env={}), root, Person(True), profile)
    assert list(session.permissions) == ["list_files", "read_file", "grep"]


def test_config_mistakes_are_errors(root: Path, tmp_path: Path):
    with pytest.raises(ValueError, match="unknown tools: shel"):
        Session(Config(permissions={"shel": "deny"}), root, Person(True))
    bad = tmp_path / "bad.toml"
    bad.write_text("[permission]\nshell = 'deny'\n")
    with pytest.raises(ValidationError):
        Config.load(bad, env={})


def test_environment_picks_the_model(tmp_path: Path):
    assert Config.load(tmp_path / "none.toml", env={"SPARK_MODEL": "openai:x"}).model == "openai:x"


def test_commands(root: Path):
    session = Session(Config(), root, Person(True))
    assert command(session, "/model anthropic:claude-opus-5-6") == "anthropic:claude-opus-5-6"
    assert "delete_file  deny" in command(session, "/tools")
    assert "0 requests" in command(session, "/usage")
    assert "Try /help" in command(session, "/nope")


@pytest.mark.parametrize(
    ("typed", "expected"), [("y\n", "Fixed"), ("n\n", "alone"), ("", "no answer, so no")]
)
def test_demo_from_the_command_line(typed: str, expected: str):
    result = CliRunner().invoke(app, ["demo"], input=typed)
    assert result.exit_code == 0, result.output
    assert expected in result.output
