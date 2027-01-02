"""Small local template and tool probe. No live game, Internet or model downloads."""

import asyncio
import hashlib
import importlib
import json
import sys
from pathlib import Path
from typing import Any

import httpx

from .config import Experiment, Profile
from .context import system_text
from .delivery import round_messages
from .inference import Inference, parameters
from .store import Data, encode
from .tools import validate

MARKER = "earlier-step-4827"
MESSAGES = [
    {"role": "user", "content": "Inspect a roster."},
    *round_messages(
        "",
        [{"id": "abc123xyz", "name": "observe", "arguments": "{}"}],
        ["Active members: 3"],
        "reasoning_content",
        MARKER,
    ),
]
TASK = """This is an isolated test of a fictional terminal interface.
Open Active Liberals, inspect that screen and return to base in ONE play call.
The keys are r, 1, Enter, Enter. Inspect the second key only.
Use exactly these keys. Make no other calls until you receive the result.
Then use a single memory write call with name report and text containing only the name of the idle person from the inspection. This is the second and final step.
<screen>
Base
R - Review
</screen>"""
REPORT = """The game returned to Base. Here is the inspection at key 2.
Active Liberals
A - Ivy       Active
B - Robin     Idle
C - Kit       Active"""


def adapter(filename: Path) -> tuple[Any, Data]:
    """Import only from the operator's local configuration, never from a campaign."""
    setup = json.loads(filename.read_text(encoding="utf-8-sig"))
    configured = Path(setup["benchmarks"])
    folder = filename.parent / configured
    if not folder.is_dir() and not configured.is_absolute():
        folder = configured  # Older CLI settings used the launch directory.
    folder = folder.resolve(strict=True)
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))
    module = importlib.import_module("agent_workload")
    if not module.__file__ or Path(module.__file__).resolve().parent != folder:
        raise ValueError("Restart the dashboard before switching inference checkouts")
    return module, setup


def digest(value: Any) -> str:
    return hashlib.sha256(encode(value).encode()).hexdigest()


async def template(profile: Profile, config: Experiment) -> Data:
    base = profile.base_url.removesuffix("/v1")
    headers = {"Authorization": f"Bearer {profile.key()}"}
    async with httpx.AsyncClient(base_url=base, headers=headers, trust_env=False, timeout=30) as client:
        props = (await client.get("/props", params={"model": config.model})).raise_for_status().json()
        slots = (await client.get("/slots", params={"model": config.model})).raise_for_status().json()
        result: Data = {
            "slot_contexts": [s.get("n_ctx") for s in slots],
            "server_context": props.get("default_generation_settings", {}).get("n_ctx"),
            "template_sha256": hashlib.sha256((props.get("chat_template") or "").encode()).hexdigest(),
            "capabilities": props.get("chat_template_caps"),
            "renders": {},
        }
        for field, with_user in (
            ("omit", False),
            ("reasoning_content", False),
            ("reasoning", False),
            ("reasoning_content", True),
        ):
            label = field + ("_then_user" if with_user else "")
            messages = [{**m} for m in MESSAGES]
            messages[1].pop("reasoning_content")
            if field != "omit":
                messages[1][field] = MARKER
            if with_user:
                messages.append({"role": "user", "content": "Continue."})
            p = parameters(config, profile)
            request = {"model": config.model, "messages": messages, "tools": p["tools"], **p["extra_body"]}
            response = await client.post("/apply-template", json=request)
            if not response.is_success:
                result["renders"][label] = {"http": response.status_code}
                continue
            rendered = response.json()["prompt"]
            result["renders"][label] = {
                "reasoning_visible": MARKER in rendered,
                "receipt_visible": "Active members: 3" in rendered,
                "rendered_bytes": len(rendered.encode()),
                "sha256": digest(rendered),
            }
        return result


def grade(response: Data, index: int) -> tuple[Data, bool]:
    calls = response["calls"]
    valid = False
    correct = False
    if len(calls) == 1 and response["finish"] in {"tool_calls", "stop"}:
        try:
            name = calls[0]["name"]
            args = json.loads(calls[0]["arguments"])
            validate(name, args)
            valid = True
            if index == 0 and name == "play":
                from .screen import expand_keys

                correct = [k.casefold() for k in expand_keys(args["keys"])] == [
                    "r",
                    "1",
                    "enter",
                    "enter",
                ] and args.get("inspect") == [2]
            if index == 1 and name == "memory":
                correct = (
                    args.get("action") == "write"
                    and args.get("name") == "report"
                    and args.get("text", "").strip() == "Robin"
                )
        except ValueError, TypeError, KeyError, AttributeError:
            pass
    return {
        "usage": response["usage"],
        "finish": response["finish"],
        "tools": [c["name"] for c in calls],
        "assistant_content": response["content"][:1000],
        "tool_calls": calls,
        "reasoning_emitted": bool(response["reasoning"]),
        "valid": valid,
        "correct": correct,
    }, valid


async def probe(profile: Profile, config: Experiment, fields: list[str], *, timeout: float = 180) -> Data:
    rendered = await template(profile, config)
    if not rendered["slot_contexts"] or min(rendered["slot_contexts"]) < config.context:
        raise ValueError(f"Insufficient server allocation for {config.context} tokens")
    report: Data = {"template": rendered, "requests": [], "parameters": parameters(config, profile)["extra_body"]}
    client = Inference(profile)

    async def generate(messages: list[Data], stage: int, field: str) -> Data:
        async with asyncio.timeout(timeout):
            answer = await client.generate(messages, config, lambda *_: None)
        row, valid = grade(answer, stage)
        report["requests"].append({"stage": stage, "field": field, "request_sha256": digest(messages), **row})
        if not valid:
            return {}
        return answer

    try:
        messages: list[Data] = [{"role": "system", "content": system_text(config)}, {"role": "user", "content": TASK}]
        first = await generate(messages, 0, "initial")
        if first and report["requests"][0]["correct"]:
            for field in fields:
                history = round_messages(
                    first["content"], first["calls"], [REPORT], "" if field == "omit" else field, first["reasoning"]
                )
                await generate(messages + history, 1, field)
    finally:
        await client.close()
    return report
