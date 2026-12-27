"""Command line: one-shot prompts, an interactive session and an offline demo."""

from __future__ import annotations

import asyncio
import os
import tempfile
from pathlib import Path
from typing import Annotated

import typer
from prompt_toolkit import PromptSession
from pydantic import ValidationError
from pydantic_ai.exceptions import AgentRunError, UserError
from rich.console import Console
from rich.markdown import Markdown
from rich.panel import Panel
from rich.text import Text

from . import __version__, demo
from .config import Config
from .profiles import Profile
from .session import Request, Session

app = typer.Typer(add_completion=False, no_args_is_help=True, help="A small terminal coding agent.")
console = Console()
os.environ.setdefault("PYDANTIC_AI_NO_BANNER", "1")

HELP = """\
/model [provider:name]  show or switch the model
/tools                  show each tool and its permission
/usage                  requests and tokens used so far
/reset                  forget the conversation
/quit                   leave"""

ModelOption = Annotated[str | None, typer.Option("--model", "-m", help="For example xai:grok-4.7")]
AgentOption = Annotated[Path | None, typer.Option("--agent", "-a", help="A TOML agent profile")]
RootOption = Annotated[
    Path, typer.Option("--root", "-C", help="Workspace folder", file_okay=False, exists=True)
]


async def ask_person(request: Request) -> bool:
    # Text, not markup: the model wrote these arguments and must not be able to restyle or hide them.
    body = Text("\n").join(Text(f"{name}: {value}") for name, value in request.args.items())
    console.print(Panel(body, title=f"Allow {request.tool}?", title_align="left", border_style="yellow"))
    try:
        answer = await asyncio.to_thread(console.input, "Allow this once? \\[y/N] ")
    except EOFError:
        console.print("no answer, so no")
        return False
    return answer.strip().lower() in {"y", "yes"}


def make_session(model: str | None, agent: Path | None, root: Path) -> Session:
    try:
        profile = Profile.load(agent) if agent else Profile()
        return Session(Config.load(), root, ask_person, profile, model)
    except (OSError, ValueError, ValidationError) as error:
        raise typer.BadParameter(str(error)) from error


async def answer(session: Session, prompt: str) -> bool:
    try:
        reply = await session.send(prompt)
    except (AgentRunError, UserError) as error:
        console.print(Text(f"{type(error).__name__}: {error}", style="red"))
        return False
    console.print(Markdown(reply))
    return True


def command(session: Session, line: str) -> str:
    name, _, value = line[1:].partition(" ")
    match name:
        case "help":
            return HELP
        case "model":
            if value.strip():
                session.model = value.strip()
            current = session.model
            return current if isinstance(current, str) else current.model_name
        case "tools":
            return "\n".join(f"{tool:<12} {permission}" for tool, permission in session.permissions.items())
        case "usage":
            used = session.usage
            return f"{used.requests} requests, {used.input_tokens} tokens in, {used.output_tokens} tokens out"
        case "reset":
            session.reset()
            return "Conversation cleared."
        case _:
            return f"No command /{name}. Try /help."


async def interactive(session: Session) -> None:
    console.print("[bold]Spark[/bold]  /help for commands, /quit to leave")
    prompts: PromptSession[str] = PromptSession()
    while True:
        try:
            line = (await prompts.prompt_async("spark> ")).strip()
        except (EOFError, KeyboardInterrupt):
            return
        if line == "/quit":
            return
        if line.startswith("/"):
            console.print(Text(command(session, line)))
        elif line:
            await answer(session, line)


@app.command()
def run(
    prompt: str, model: ModelOption = None, agent: AgentOption = None, root: RootOption = Path(".")
) -> None:
    """Send one prompt and print the reply."""
    if not asyncio.run(answer(make_session(model, agent, root), prompt)):
        raise typer.Exit(1)


@app.command()
def chat(model: ModelOption = None, agent: AgentOption = None, root: RootOption = Path(".")) -> None:
    """Start an interactive session."""
    asyncio.run(interactive(make_session(model, agent, root)))


@app.command(name="demo")
def run_demo() -> None:
    """Fix a planted bug with a scripted model. No key, no network."""
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        demo.write_files(root)
        console.print(Text(f"spark> {demo.PROMPT}", style="bold"))
        asyncio.run(answer(Session(Config(), root, ask_person, model=demo.model()), demo.PROMPT))
        console.print(Panel(Text((root / "stats.py").read_text(encoding="utf-8").strip()), title="stats.py"))


@app.command()
def version() -> None:
    """Print the version."""
    console.print(__version__)
