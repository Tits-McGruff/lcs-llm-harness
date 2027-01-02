"""OpenAI-compatible chat streaming, separate from campaign control and retries."""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncGenerator, Callable
from typing import Any, cast
from uuid import uuid4

import httpx
from openai import AsyncOpenAI

from .config import Experiment, Profile
from .store import Data, encode
from .tools import TOOLS

type Delta = Callable[[str, str], None]


def estimate(text: str) -> int:
    # Fallback for local servers that omit usage. Deliberately allow headroom for dense grids.
    return max(1, (len(text.encode("utf-8")) + 2) // 3)


def estimate_prompt(messages: list[Data]) -> int:
    return estimate(encode(messages)) + estimate(encode(TOOLS)) + 6 * len(messages) + 20


def parameters(config: Experiment, profile: Profile) -> Data:
    extra = profile.extra_body.copy()
    if config.top_k is not None:
        extra["top_k"] = config.top_k
    if config.seed is not None:
        extra["seed"] = config.seed
    if config.reasoning in ("on", "off"):
        extra["chat_template_kwargs"] = {
            **extra.get("chat_template_kwargs", {}),
            "enable_thinking": config.reasoning == "on",
        }
    elif config.reasoning != "default":
        extra["reasoning_effort"] = config.reasoning
    result: Data = {
        "model": config.model,
        "max_tokens": config.max_tokens,
        "tools": TOOLS,
        "extra_body": extra,
        "stream": profile.stream,
    }
    if profile.stream and profile.include_usage:
        result["stream_options"] = {"include_usage": True}
    for name in ("temperature", "top_p"):
        if (value := getattr(config, name)) is not None:
            result[name] = value
    return result


class Output:
    """Assemble deltas by tool index. Never act on partial argument strings."""

    def __init__(self, emit: Delta):
        self.emit = emit
        self.content = ""
        self.reasoning = ""
        self.calls: dict[int, Data] = {}
        self.pending = ""
        self.thinking = False
        self.finish = ""
        self.usage: Data = {}
        self.timings: Data = {}
        self.started = time.monotonic()
        self.first: float | None = None

    def add(self, field: str, value: str) -> None:
        if not value:
            return
        if self.first is None:
            self.first = time.monotonic()
        if field == "reasoning":
            self.reasoning += value
        else:
            self.content += value
        self.emit(field, value)

    def tagged(self, value: str, final: bool = False) -> None:
        self.pending += value
        while self.pending:
            tag = "</think>" if self.thinking else "<think>"
            field = "reasoning" if self.thinking else "content"
            if tag in self.pending:
                part, self.pending = self.pending.split(tag, 1)
                self.add(field, part)
                self.thinking = not self.thinking
                continue
            # A tag can be split across arbitrary network chunks.
            hold = 0 if final else max((i for i in range(1, len(tag)) if self.pending.endswith(tag[:i])), default=0)
            deliver = len(self.pending) - hold
            self.add(field, self.pending[:deliver])
            self.pending = self.pending[deliver:]
            break

    def feed(self, packet: Data) -> None:
        self.usage = packet.get("usage") or self.usage
        self.timings = packet.get("timings") or self.timings
        for choice in packet.get("choices") or []:
            if choice.get("index", 0) != 0:
                continue
            self.finish = choice.get("finish_reason") or self.finish
            delta = choice.get("delta") or choice.get("message") or {}
            thought = delta.get("reasoning_content") or delta.get("reasoning")
            if isinstance(thought, str):
                self.add("reasoning", thought)
            self.tagged(delta.get("content") or "")
            for pos, item in enumerate(delta.get("tool_calls") or []):
                if self.first is None:
                    self.first = time.monotonic()
                idx = item.get("index", pos)
                call = self.calls.setdefault(idx, {"id": "", "name": "", "arguments": ""})
                if item.get("id"):
                    call["id"] = item["id"]
                func = item.get("function") or {}
                name = func.get("name") or ""
                if name and name != call["name"]:
                    call["name"] += name
                args = func.get("arguments") or ""
                if not isinstance(args, str):
                    args = encode(args)
                call["arguments"] += args
                self.emit("call", name + args)

    def result(self, messages: list[Data]) -> Data:
        self.tagged("", True)
        if not self.finish:
            raise ConnectionError("Inference stream closed without a finish reason")
        calls = [self.calls[k] for k in sorted(self.calls)]
        used = set()
        for call in calls:
            if not call["id"] or call["id"] in used:
                call["id"] = "call_" + uuid4().hex[:16]
            used.add(call["id"])
        now = time.monotonic()
        prompt = self.usage.get("prompt_tokens")
        completion = self.usage.get("completion_tokens")
        generated = self.reasoning + self.content + encode(calls)
        duration = (self.timings.get("predicted_ms") or 0) / 1000 or now - (self.first or self.started)
        if duration < 0.01:
            duration = now - self.started
        stats = {
            "estimated": not (prompt and completion),
            "prompt": prompt or estimate_prompt(messages),
            "completion": completion or estimate(generated),
            "cached": (self.usage.get("prompt_tokens_details") or {}).get("cached_tokens")
            or self.timings.get("cache_n", 0),
            "cache_reported": "cache_n" in self.timings
            or "cached_tokens" in (self.usage.get("prompt_tokens_details") or {}),
            "prompt_seconds": (self.timings.get("prompt_ms") or 0) / 1000,
            "evaluated": self.timings.get("prompt_n"),
            "reasoning_chars": len(self.reasoning),
            "reasoning_tokens": (self.usage.get("completion_tokens_details") or {}).get("reasoning_tokens"),
            "generation_seconds": round(duration, 4),
            "seconds": round(now - self.started, 4),
            "first_token_seconds": round((self.first or now) - self.started, 4),
        }
        return {
            "content": self.content,
            "reasoning": self.reasoning,
            "calls": calls,
            "finish": self.finish,
            "usage": stats,
        }


class Inference:
    def __init__(self, profile: Profile, *, transport: httpx.AsyncBaseTransport | None = None):
        self.profile = profile
        self.client = AsyncOpenAI(
            base_url=profile.base_url,
            api_key=profile.key(),
            max_retries=0,
            timeout=httpx.Timeout(profile.timeout),
            http_client=httpx.AsyncClient(
                trust_env=False, follow_redirects=False, transport=transport, timeout=profile.timeout
            ),
        )

    async def packets(self, messages: list[Data], config: Experiment) -> AsyncGenerator[Data]:
        response: Any = await self.client.chat.completions.create(
            messages=cast(Any, messages), **parameters(config, self.profile)
        )
        if self.profile.stream:
            async with response:
                async for chunk in response:
                    yield chunk.model_dump(exclude_none=True)
        else:
            yield response.model_dump(exclude_none=True)

    async def generate(self, messages: list[Data], config: Experiment, emit: Delta) -> Data:
        output = Output(emit)
        async with asyncio.timeout(self.profile.total_timeout):
            packets = self.packets(messages, config)
            try:
                while True:
                    async with asyncio.timeout(self.profile.timeout):
                        packet = await anext(packets, None)
                    if packet is None:
                        break
                    output.feed(packet)
            finally:
                await packets.aclose()
        return output.result(messages)

    async def models(self) -> list[str]:
        if self.profile.native_config:
            from .qualification import adapter

            _, setup = adapter(self.profile.native_config)
            return [setup["models"][self.profile.native]["id"]]
        async with asyncio.timeout(8):
            return [m.id for m in (await self.client.models.list()).data]

    async def close(self) -> None:
        await self.client.close()
