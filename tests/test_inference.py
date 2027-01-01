"""Exercise the actual SDK stream parser without a model server or game."""

import asyncio
import json
from collections import deque

import httpx
import pytest
from hypothesis import given
from hypothesis import strategies as st

from lcs_harness.agent import Agent
from lcs_harness.config import Experiment, Profile
from lcs_harness.inference import Inference, Output, parameters
from lcs_harness.session import Session
from lcs_harness.store import Data, encode

PROFILE = Profile(base_url="http://localhost:8888/v1", model="model", retries=1)


def chunk(delta: Data, finish=None) -> Data:
    return {
        "id": "test",
        "model": "mock",
        "created": 0,
        "object": "chat.completion.chunk",
        "choices": [{"index": 0, "delta": delta, "finish_reason": finish}],
    }


def call(name: str, arguments: str, index: int = 0) -> Data:
    return {
        "index": index,
        "type": "function",
        "id": f"call_{index}",
        "function": {"name": name, "arguments": arguments},
    }


def sse(*chunks: Data) -> httpx.Response:
    content = "".join(f"data: {encode(msg)}\n\n" for msg in chunks) + "data: [DONE]\n\n"
    return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=content)


def action(*tools: Data, finish="tool_calls") -> httpx.Response:
    return sse(chunk({"tool_calls": list(tools)}, finish))


def build(session: Session, *responses: httpx.Response, turns: int = 1) -> tuple[Agent, list[Data]]:
    queue = deque(responses)
    requests = []

    def next_response(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/chat/completions"
        requests.append(json.loads(request.content))
        return queue.popleft()

    def factory(profile: Profile):
        return Inference(profile, transport=httpx.MockTransport(next_response))

    agent = Agent(session, PROFILE, factory=factory)
    agent.config = agent.config.model_copy(update={"turn_limit": turns})
    return agent, requests


@given(st.lists(st.integers(1, 8), min_size=1, max_size=35))
def test_thought_tags_survive_arbitrary_fragmentation(sizes):
    text = "alpha<think>reason & reason</think>after <thing> <think>two</think>end"
    output = Output(lambda *_: None)
    for size in sizes:
        output.tagged(text[:size])
        text = text[size:]
    output.tagged(text, True)
    assert output.reasoning == "reason & reasontwo"
    assert output.content == "alphaafter <thing> end"


async def test_interleaved_calls_measured_usage_and_private_reasoning(session: Session):
    first = sse(
        chunk({"reasoning_content": "streamed thought"}),
        chunk({"content": "Planning."}),
        chunk({"tool_calls": [call("memory", '{"action":"write","text":'), call("play", '{"keys":["a', 1)]}),
        chunk(
            {
                "tool_calls": [
                    {"index": 1, "function": {"arguments": 'b"]}'}},
                    {"index": 0, "function": {"arguments": '"note"}'}},
                ]
            },
            "tool_calls",
        ),
        {
            "id": "test",
            "object": "chat.completion.chunk",
            "model": "mock",
            "created": 0,
            "choices": [],
            "usage": {
                "prompt_tokens": 1500,
                "completion_tokens": 75,
                "total_tokens": 1575,
                "prompt_tokens_details": {"cached_tokens": 412},
            },
            "timings": {"predicted_ms": 1500},
        },
    )
    second = action(call("compact", encode({"summary": "Use menu B now"})))
    agent, requests = build(session, first, second, turns=2)
    assert "2 turns" in await agent.run()
    assert session.store.item("note", "scratchpad") == "note"
    assert session.store.stats["keys"] == 2
    assert session.store.get("handoff") == "Use menu B now"
    assert session.store.stats["cached"] == 412
    assert session.store.stats["estimated"] == 1
    output = session.store.events(kind="assistant", forward=True)[0]["body"]
    assert output["reasoning"] == "streamed thought"
    assert output["usage"]["generation_seconds"] == 1.5
    assert "streamed thought" not in encode(requests[1])
    assert [m["role"] for m in requests[1]["messages"]][-3:] == ["assistant", "tool", "tool"]
    assert "key=b" in requests[1]["messages"][-1]["content"]


async def test_non_streaming_and_omitted_usage(session: Session):
    data = {
        "id": "x",
        "object": "chat.completion",
        "created": 0,
        "model": "mock",
        "choices": [
            {
                "index": 0,
                "message": {
                    "role": "assistant",
                    "reasoning": "abc",
                    "content": "hi",
                    "tool_calls": [call("play", '{"keys":["a"]}')],
                },
                "finish_reason": "tool_calls",
            }
        ],
    }
    agent, requests = build(session, httpx.Response(200, json=data))
    agent.profile = PROFILE.model_copy(update={"stream": False})
    await agent.run()
    assert requests[0]["stream"] is False and "stream_options" not in requests[0]
    assert session.store.stats["keys"] == 1 and session.store.stats["estimated"] == 1
    assert session.store.events(kind="assistant")[0]["body"]["reasoning"] == "abc"


async def test_overflow_rebuild_then_transient_retry_does_not_duplicate_input(session: Session, monkeypatch):
    async def instant(_: float):
        await asyncio.sleep(0)

    agent, requests = build(
        session,
        httpx.Response(400, json={"error": {"message": "maximum context length exceeded"}}),
        httpx.Response(503, text="temporarily busy"),
        action(call("play", '{"keys":["x"]}')),
    )
    monkeypatch.setattr(agent, "wait", instant)
    assert "1 turns" in await agent.run()
    assert len(requests) == 3
    assert session.store.stats["keys"] == session.store.stats["retries"] == session.store.stats["resets"] == 1


@pytest.mark.parametrize(
    "response",
    [
        action(call("play", '{"keys":["x"]}'), finish="length"),
        action(call("play", "{bad"), call("play", '{"keys":["b"]}', 1)),
        action(call("play", '{"guard":"not here","keys":["A"]}'), call("play", '{"keys":["z"]}', 1)),
        action(call("absent", "{}")),
        action(call("play", "null")),
    ],
)
async def test_invalid_truncated_or_failed_guard_cannot_dispatch_remaining_tools(session: Session, response):
    agent, _ = build(session, response)
    await agent.run()
    assert session.store.stats["keys"] == 0
    assert session.store.latest("result") is not None


async def test_broken_stream_records_partial_and_never_executes(session: Session):
    interrupted = sse(chunk({"content": "partial", "tool_calls": [call("play", '{"keys":["x"]}')]}))
    agent, _ = build(session, interrupted)
    agent.profile = PROFILE.model_copy(update={"retries": 0})
    with pytest.raises(ConnectionError):
        await agent.run()
    assert session.store.stats["keys"] == 0
    assert session.store.events(kind="partial")[0]["body"]["content"] == "partial"


async def test_guidance_cancels_inflight_without_stale_input(session: Session):
    pending = asyncio.Event()

    class WaitingClient(Inference):
        async def generate(self, messages, config, emit):
            emit("reasoning", "still thinking")
            pending.set()
            await asyncio.sleep(30)
            raise AssertionError("request should have been cancelled")

    agent = Agent(session, PROFILE, factory=WaitingClient)
    task = asyncio.create_task(agent.run())
    await asyncio.wait_for(pending.wait(), 3)
    agent.interrupt()
    assert "Paused" in await asyncio.wait_for(task, 2)
    assert session.store.stats["keys"] == 0
    assert session.store.events(kind="partial")[0]["body"]["reasoning"] == "still thinking"


async def test_loop_pauses_after_warning_and_reset(session: Session):
    agent, _ = build(session, *[action(call("observe", "{}")) for _ in range(8)], turns=0)
    assert "Repetition" in await agent.run()
    assert [e["body"]["response"] for e in session.store.events(kind="loop", forward=True)] == [
        "warn",
        "reset",
        "pause",
    ]


async def test_procedure_authored_across_turns_can_act_without_extra_inference(session: Session):
    save = {"action": "save", "name": "select", "steps": [{"keys": ["{letter}"], "capture": {"first": 2, "last": 2}}]}
    run = {"action": "run", "name": "select", "rows": [{"letter": "a"}, {"letter": "b"}]}
    agent, requests = build(
        session, action(call("procedure", encode(save))), action(call("procedure", encode(run))), turns=2
    )
    await agent.run()
    assert len(requests) == 2 and session.store.stats["procedures"] == 1
    assert session.store.stats["procedure_finishes"] == 1 and session.store.stats["procedure_keys"] == 2
    assert session.store.stats["keys"] == 2
    assert (session.store.latest("result") or {})["body"]["output"]["captures"][1]["lines"] == ["key=b"]


async def test_save_a_play_batch_and_reuse_it_without_retyping_steps(session: Session):
    batch = {
        "keys": ["a", "b"],
        "guard": "Roster",
        "checks": [{"at": 1, "expect": "key=a"}],
        "inspect": [1],
        "after": "key=b",
    }
    agent, requests = build(
        session,
        action(call("play", encode({**batch, "save_as": "survey"}))),
        action(call("procedure", '{"action":"run","name":"survey"}')),
        turns=2,
    )
    await agent.run()
    assert session.store.item("procedure", "survey") == {"steps": [batch]}
    assert "repeat_with_procedure" in requests[1]["messages"][-1]["content"]
    assert session.store.stats["procedure_writes"] == session.store.stats["procedure_finishes"] == 1
    assert session.store.stats["procedure_keys"] == 2 and session.store.stats["keys"] == 4
    assert all(
        "key=a" in event["body"]["output"]["inspected"][0]["screen"] for event in session.store.events(kind="result")
    )


async def test_only_keep_complete_play_batches_and_check_new_names_before_input(session: Session):
    agent = Agent(session, PROFILE)
    trial = {"keys": ["a", "b"], "save_as": "test"}
    failed = await agent.dispatch("play", {**trial, "after": "missing"})
    assert failed["sent"] == 2 and "interrupted" in failed and not session.store.items()
    await agent.dispatch("play", trial)
    before = session.store.last_id
    for name in ("test", "", " leading "):
        with pytest.raises(ValueError):
            await agent.dispatch("play", {**trial, "save_as": name})
    with pytest.raises(ValueError):
        await agent.dispatch("procedure", {"action": "save", "name": "recursive", "steps": [trial]})
    assert session.store.last_id == before
    assert session.store.stats["procedure_writes"] == 1


def test_sampling_and_reasoning_parameters():
    profile = PROFILE.model_copy(
        update={"include_usage": False, "extra_body": {"top_k": 40, "chat_template_kwargs": {"arg": 1}}}
    )
    exp = Experiment(name="E", reasoning="on", temperature=None, top_p=0.88)
    body = parameters(exp, profile)
    assert "temperature" not in body and "stream_options" not in body
    assert body["extra_body"]["chat_template_kwargs"] == {"arg": 1, "enable_thinking": True}
    assert body["top_p"] == 0.88
    body = parameters(exp.model_copy(update={"reasoning": "high"}), profile)
    assert body["extra_body"]["reasoning_effort"] == "high"
    assert "enable_thinking" not in profile.extra_body["chat_template_kwargs"]


async def test_changed_screen_discards_stale_model_actions(session: Session, monkeypatch):
    from lcs_harness.screen import Screen

    class Delayed(Inference):
        async def generate(self, messages, config, emit):
            assert session.terminal
            monkeypatch.setattr(session.terminal, "frame", Screen(10, ("Surprise!",)))
            await asyncio.sleep(0.45)
            output = Output(emit)
            output.feed(chunk({"tool_calls": [call("play", '{"keys":["x"]}')]}, "tool_calls"))
            return output.result(messages)

    agent = Agent(session, PROFILE, factory=Delayed)
    agent.config = agent.config.model_copy(update={"turn_limit": 1})
    await agent.run()
    assert session.store.stats["keys"] == 0
    assert session.store.stats["interruptions"] == 1
    assert session.screen.text == "Surprise!"
