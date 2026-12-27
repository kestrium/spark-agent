# Spark

A small terminal coding agent you can read in one sitting. It works in one folder, asks before it changes anything, and stops when it hits a limit you set.

![Spark finds a bug, asks before editing, then reports the fix](docs/demo.svg)

Built on [Pydantic AI](https://pydantic.dev/docs/ai/). Runs on Grok by default, and on OpenAI, Anthropic or any other provider Pydantic AI supports.

## Try it without a key

You need [uv](https://docs.astral.sh/uv/) and Python 3.11 or newer.

```bash
git clone https://github.com/maverick-jackson/spark-agent.git
cd spark-agent
uv sync
uv run spark demo
```

The demo plants a bug in a temporary folder. A scripted model finds it and asks to fix it. Answer `n` and see what happens.

## Use it for real

```bash
export XAI_API_KEY=...
uv run spark chat -C ~/code/my-project
uv run spark run "Where is the retry logic?" -C ~/code/my-project
uv run spark chat --model openai:gpt-6.3-astra      # needs OPENAI_API_KEY
uv run spark chat --agent examples/reviewer.toml    # read-only reviewer
```

In a chat: `/model`, `/tools`, `/usage`, `/reset`, `/help`, `/quit`.

## What it is allowed to do

| Tool | Default | |
|---|---|---|
| `list_files`, `read_file`, `grep` | allow | Runs without asking |
| `edit_file`, `shell` | ask | Shows you the full arguments and waits |
| `delete_file` | deny | Hidden from the model |

Change any of them in `~/.config/spark/config.toml`. [examples/config.toml](examples/config.toml) shows every setting. `SPARK_MODEL` overrides the model.

## Design choices

- **Denied means absent.** A denied tool is never sent to the model. It cannot be argued into using something it does not know about.
- **No answer means no.** If there is nobody to ask, as in a script, the call is refused and the model is told.
- **File tools stay in the folder.** Paths are resolved first, so `../`, absolute paths and links that point outside are all refused.
- **A timeout kills the whole process tree.** Stopping only the shell would leave the programs it started running.
- **A failed turn leaves no trace in the history.** The conversation moves forward only when a turn finishes, so a limit or a provider error cannot leave it half done.
- **An agent is a small TOML file.** Instructions, a tool list and an optional model. See [examples/reviewer.toml](examples/reviewer.toml).

## What it does not protect you from

The folder limit covers the file tools, not `shell`. An approved command can do anything your account can do, so read it before you say yes, or set `shell = "deny"`. For untrusted code, use a container.

Token limits are checked after each response, so a turn can pass the limit by one response. Set a cap with your provider too.

## Layout

| File | What it holds |
|---|---|
| [session.py](spark/session.py) | The agent loop, approvals, limits and history |
| [tools.py](spark/tools.py) | The six tools and the folder check |
| [config.py](spark/config.py), [profiles.py](spark/profiles.py) | Settings and agent files |
| [cli.py](spark/cli.py) | Commands and the approval prompt |
| [demo.py](spark/demo.py) | The scripted model |

To add a tool, write a method on `Workspace` with a docstring and list it in `tools()`.

## Tests

```bash
uv run pytest
```

The tests use scripted models, including one that tries to delete a file it was not offered and one that tries to read outside the folder. They cost nothing to run. They check the controls, not how well a real model writes code. I have not run it against a live model since the 0.2 rewrite.

## License

[MIT](LICENSE). Not affiliated with xAI, Pydantic, OpenAI or Anthropic.
