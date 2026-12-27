"""One conversation: the agent loop, the approval gate, usage limits and history."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic_ai import (
    Agent,
    DeferredToolRequests,
    DeferredToolResults,
    Tool,
    ToolApproved,
    ToolDenied,
    UsageLimitExceeded,
    UsageLimits,
)
from pydantic_ai.messages import ModelMessage
from pydantic_ai.models import Model
from pydantic_ai.usage import RunUsage

from .config import Config, Permission
from .profiles import Profile
from .tools import Workspace


@dataclass(frozen=True)
class Request:
    tool: str
    args: dict[str, Any]


Approver = Callable[[Request], Awaitable[bool]]


class Session:
    def __init__(
        self,
        config: Config,
        root: Path,
        approve: Approver,
        profile: Profile | None = None,
        model: Model | str | None = None,
    ) -> None:
        self.config = config
        self.profile = profile or Profile()
        self.model: Model | str = model or self.profile.model or config.model
        self.usage = RunUsage()
        self._approve = approve
        self._history: list[ModelMessage] = []

        specs = {spec.name: spec for spec in Workspace(root, config.limits).tools()}
        wanted = list(specs) if self.profile.tools is None else self.profile.tools
        if unknown := (set(wanted) | set(config.permissions)) - set(specs):
            raise ValueError(f"unknown tools: {', '.join(sorted(unknown))}")
        self.permissions: dict[str, Permission] = {
            name: config.permissions.get(name, specs[name].default) for name in wanted
        }
        self._agent = Agent[object, str | DeferredToolRequests](
            name=self.profile.name,
            instructions=self.profile.instructions,
            output_type=[str, DeferredToolRequests],
            # A denied tool is never offered to the model, so there is nothing to talk it into.
            tools=[
                Tool(specs[name].run, requires_approval=permission == "ask")
                for name, permission in self.permissions.items()
                if permission != "deny"
            ],
            retries=2,
        )

    async def send(self, prompt: str) -> str:
        """Run one prompt to the end. History only moves forward when the whole turn finishes."""
        usage = RunUsage()
        limits = UsageLimits(
            request_limit=self.config.limits.requests, total_tokens_limit=self.config.limits.total_tokens
        )
        message: str | None = prompt
        history = self._history
        decisions: DeferredToolResults | None = None
        try:
            while True:
                result = await self._agent.run(
                    message,
                    model=self.model,
                    message_history=history,
                    deferred_tool_results=decisions,
                    usage=usage,
                    usage_limits=limits,
                )
                history = result.all_messages()
                if isinstance(result.output, str):
                    self._history = history
                    return result.output
                message, decisions = None, await self._decide(result.output)
        except UsageLimitExceeded as error:
            return f"Stopped: {error}"
        finally:
            self.usage.incr(usage)

    async def _decide(self, requests: DeferredToolRequests) -> DeferredToolResults:
        approvals: dict[str, bool | ToolApproved | ToolDenied] = {}
        for call in requests.approvals:
            approved = await self._approve(Request(call.tool_name, call.args_as_dict()))
            approvals[call.tool_call_id] = (
                ToolApproved() if approved else ToolDenied("The user said no to this call.")
            )
        return DeferredToolResults(approvals=approvals)

    def reset(self) -> None:
        self._history = []
