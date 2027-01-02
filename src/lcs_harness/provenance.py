"""Capture the actual experiment inputs locally without copying host credentials."""

from __future__ import annotations

import hashlib
import subprocess
from functools import cache
from importlib.metadata import version
from pathlib import Path
from typing import Any

from . import docker
from .config import Experiment, Profile
from .context import reasoning_field, system_text
from .inference import parameters
from .qualification import digest
from .store import Data
from .tools import TOOLS


@cache
def build() -> Data:
    source = Path(__file__).parent
    root = source.parents[1]
    result: Data = {
        "version": version("lcs-llm-harness"),
        "workspace_image": docker.image(),
        "source_sha256": digest(
            [(p.name, hashlib.sha256(p.read_bytes()).hexdigest()) for p in sorted(source.glob("*.py"))]
        ),
    }
    if (root / ".git").exists() and (root / "src" / "lcs_harness").resolve() == source.resolve():
        result["runners"] = {
            name: hashlib.sha256(path.read_bytes()).hexdigest()
            for name in ("study.py", "plan.py", "qualify.py")
            if (path := root / "scripts" / name).exists()
        }
        try:

            def git(*args: str) -> str:
                return subprocess.check_output(
                    ["git", *args], cwd=root, stderr=subprocess.DEVNULL, timeout=4, text=True
                ).strip()

            result.update(commit=git("rev-parse", "HEAD"), dirty=bool(git("status", "--porcelain")))
        except OSError, subprocess.SubprocessError:
            pass
    return result


def public_settings(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            k: "[redacted]"
            if any(
                secret in k.casefold()
                for secret in ("password", "secret", "api_key", "access_token", "authorization", "bearer", "credential")
            )
            else public_settings(v)
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [public_settings(v) for v in value]
    return value


def manifest(config: Experiment, profile: Profile) -> Data:
    request = parameters(config, profile)
    request.pop("tools")
    prompt = system_text(config)
    return {
        "harness": build(),
        "system_prompt": prompt,
        "system_sha256": digest(prompt),
        "tools": TOOLS,
        "tools_sha256": digest(TOOLS),
        "settings": config.model_dump(),
        "profile": public_settings(profile.model_dump(exclude={"key_env", "native_config"})),
        "request_parameters": public_settings(request),
        "reasoning_field": reasoning_field(config, profile),
        "requested_context": config.context,
        "libraries": {name: version(name) for name in ("openai", "pydantic")},
    }
