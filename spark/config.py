"""Settings from a TOML file, then environment variables on top."""

from __future__ import annotations

import os
import tomllib
from collections.abc import Mapping
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Permission = Literal["allow", "ask", "deny"]


def config_dir(env: Mapping[str, str] = os.environ) -> Path:
    base = env.get("XDG_CONFIG_HOME")
    return (Path(base) if base else Path.home() / ".config") / "spark"


class Limits(BaseModel):
    """Caps for one prompt. They stop a loop before it turns into a bill."""

    model_config = ConfigDict(extra="forbid")

    requests: int = Field(default=25, gt=0)
    total_tokens: int = Field(default=200_000, gt=0)
    shell_timeout: float = Field(default=60, gt=0)
    output_chars: int = Field(default=20_000, gt=0)


class Config(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model: str = "xai:grok-4.7"
    permissions: dict[str, Permission] = Field(default_factory=dict)
    limits: Limits = Field(default_factory=Limits)

    @classmethod
    def load(cls, path: Path | None = None, env: Mapping[str, str] = os.environ) -> Config:
        path = path or config_dir(env) / "config.toml"
        data = tomllib.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        if model := env.get("SPARK_MODEL"):
            data["model"] = model
        return cls.model_validate(data)
