"""Trusted host settings and independently editable experiment parameters."""

import ipaddress
import os
import tomllib
from pathlib import Path
from typing import Any, Literal, Self
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from . import lcs


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=False, allow_inf_nan=False)


class Profile(Strict):
    base_url: str = ""
    native_config: Path | None = None
    native: str | None = Field(None, pattern=r"^[a-zA-Z0-9_-]+$")
    model: str
    key_env: str | None = None
    extra_body: dict[str, Any] = Field(default_factory=dict)
    stream: bool = True
    include_usage: bool = True
    timeout: float = Field(180, ge=5, le=3600)
    total_timeout: float = Field(3600, ge=5, le=86400)
    recover_outages: bool = True
    reasoning_field: Literal["auto", "omit", "reasoning", "reasoning_content"] = "auto"
    retries: int = Field(3, ge=0, le=8)
    context: int = Field(32768, ge=4096, le=2_000_000)

    @model_validator(mode="after")
    def endpoint(self) -> Self:
        if bool(self.native) != bool(self.native_config) or bool(self.native) == bool(self.base_url):
            raise ValueError("Supply either base_url or a local native_config and native alias")
        return self

    @property
    def label(self) -> str:
        return self.base_url or f"Local worker · {self.native}"

    @field_validator("base_url")
    @classmethod
    def validate_url(cls, value: str) -> str:
        if not value:
            return value  # The endpoint validator requires a native worker in this case.
        url = urlsplit(value)
        if (
            url.scheme not in ("http", "https")
            or not url.hostname
            or url.username
            or url.password
            or url.query
            or url.fragment
        ):
            raise ValueError("Use an HTTP(S) endpoint without credentials, query or fragment")
        return value.rstrip("/")

    @field_validator("extra_body")
    @classmethod
    def protect_request(cls, values: dict) -> dict:
        forbidden = {
            "model",
            "stream",
            "messages",
            "tools",
            "stream_options",
            "max_tokens",
            "max_completion_tokens",
            "api_key",
            "headers",
        }
        if keys := forbidden.intersection(values):
            raise ValueError(f"Reserved parameters: {sorted(keys)}")
        return values

    def key(self) -> str:
        if not self.key_env:
            return "local"
        if not (value := os.environ.get(self.key_env)):
            raise ValueError(f"Set {self.key_env} in the server environment")
        return value


def defaults() -> dict[str, Profile]:
    return {
        "llama.cpp": Profile(base_url="http://127.0.0.1:8080/v1", model="local-model"),
        "LM Studio": Profile(base_url="http://127.0.0.1:1234/v1", model="local-model"),
        "Ollama": Profile(base_url="http://127.0.0.1:11434/v1", model="qwen3:8b", context=8192),
    }


class Dashboard(Strict):
    host: str = "127.0.0.1"
    port: int = Field(default=8765, ge=1, le=65535)

    @field_validator("host")
    @classmethod
    def validate_host(cls, value: str) -> str:
        return str(ipaddress.IPv4Address(value))


class Workspace(Strict):
    wsl_distribution: str | None = Field(default=None, pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,62}$")
    memory_mib: int = Field(default=4096, gt=0)
    cpus: float | None = Field(default=None, gt=0)
    pids_limit: int = Field(default=1024, ge=0)
    timeout: int = Field(default=1800, ge=0)

    def docker(self) -> list[str]:
        if self.wsl_distribution:
            return [
                "wsl.exe",
                "--distribution",
                self.wsl_distribution,
                "--user",
                "root",
                "--cd",
                "/",
                "--exec",
                "docker",
            ]
        return ["docker"]


class Settings(Strict):
    workspace: Workspace = Field(default_factory=Workspace)
    dashboard: Dashboard = Field(default_factory=Dashboard)
    game_dir: Path | None = Field(default_factory=lcs.discover)
    data_dir: Path = Path("var")
    profiles: dict[str, Profile] = Field(default_factory=defaults, min_length=1)

    @classmethod
    def load(cls, path: Path) -> Self:
        data = tomllib.loads(path.read_text(encoding="utf-8-sig")) if path.is_file() else {}
        if "profiles" in data:
            data["profiles"] = {**defaults(), **data["profiles"]}
        settings = cls.model_validate(data)
        settings.data_dir = (path.parent / settings.data_dir).resolve()
        if settings.game_dir:
            settings.game_dir = (path.parent / settings.game_dir).resolve()
        for profile in settings.profiles.values():
            if profile.native_config:
                profile.native_config = (path.parent / profile.native_config).resolve()
        return settings

    @property
    def installation(self) -> Path:
        if not self.game_dir:
            raise ValueError("Set game_dir in harness.local.toml to the directory containing crimesquad.exe.")
        return self.game_dir

    def profile(self, name: str) -> Profile:
        if name not in self.profiles:
            raise ValueError(f"Unknown server profile {name!r}. Check harness.local.toml.")
        return self.profiles[name]


class Experiment(Strict):
    name: str = Field(min_length=1, max_length=100)
    objective: str = Field(
        default="Learn to play Liberal Crime Squad and win a campaign.", min_length=1, max_length=4000
    )
    system_prompt: str = Field(default="", max_length=6000)
    prompt_mode: Literal["guided", "neutral", "replace"] = "neutral"
    memory_policy: Literal["handoff", "recent"] = "recent"
    reasoning_history: Literal["profile", "omit", "reasoning", "reasoning_content"] = "profile"
    seed: int | None = Field(None, ge=0, le=2**31 - 1)
    top_k: int | None = Field(None, ge=0, le=10000)
    profile: str = "llama.cpp"
    model: str = Field(default="local-model", min_length=1, max_length=200)
    temperature: float | None = Field(default=0.7, ge=0, le=2)
    top_p: float | None = Field(default=None, gt=0, le=1)
    context: int = Field(default=32768, ge=4096, le=2_000_000)
    max_tokens: int = Field(default=1024, ge=64, le=65536)
    reasoning: Literal["default", "on", "off", "none", "low", "medium", "high"] = "default"
    delay: float = Field(default=0.4, ge=0, le=600)
    turn_limit: int = Field(default=0, ge=0, le=1_000_000)

    @field_validator("name", "objective", "model")
    @classmethod
    def nonblank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Supply a nonempty value")
        return value.strip()

    @model_validator(mode="after")
    def budget(self) -> Self:
        if self.prompt_mode == "replace" and not self.system_prompt.strip():
            raise ValueError("Supply the replacement prompt")
        if self.context - self.max_tokens < 3072:
            raise ValueError("Leave at least 3072 tokens for tools and game observations")
        return self


class NewCampaign(Strict):
    config: Experiment
    checkpoint_from: str | None = None
    checkpoint_at: int | None = Field(None, ge=1, le=2**63 - 1)
    manual: bool = False
    documents: str = Field(default="", max_length=500_000)
    inherit_from: str | None = None
    inherit_notes: bool = False
    inherit_software: bool = False
    inherit_knowledge: bool = False
