"""Regression tests at the boundary between the journal, the provider and the console."""

import asyncio
from types import SimpleNamespace

import httpx
import pytest

from lcs_harness import lcs
from lcs_harness.agent import Agent
from lcs_harness.batch import PlayRequest
from lcs_harness.campaign import Registry
from lcs_harness.config import Experiment, NewCampaign, Profile, Settings
from lcs_harness.context import Window, system_text
from lcs_harness.delivery import open_mail, receipt
from lcs_harness.inference import Inference, Output
from lcs_harness.memory import Memory, add_document
from lcs_harness.screen import Screen
from lcs_harness.session import Session
from lcs_harness.store import Data, Store, encode
from lcs_harness.web import snapshot
from lcs_harness.windows import WindowsTerminal

PROFILE = Profile(model="test", base_url="http://localhost", reasoning_field="reasoning_content")


def result(name: str = "play", args: Data | None = None, *, finish="tool_calls") -> Data:
    o = Output(lambda *_: None)
    o.feed(
        {
            "choices": [
                {
                    "finish_reason": finish,
                    "delta": {
                        "reasoning_content": "earlier model output",
                        "tool_calls": [
                            {
                                "id": "t",
                                "function": {
                                    "name": name,
                                    "arguments": encode(args or {"keys": ["a", "b"], "inspect": [1]}),
                                },
                            }
                        ],
                    },
                }
            ]
        }
    )
    return o.result([])


def player(session: Session, answers: list, requests: list, turns: int = 1) -> Agent:
    class Local(Inference):
        async def generate(self, messages, config, emit):
            requests.append(encode(messages))
            item = answers.pop(0)
            if isinstance(item, Exception):
                raise item
            return item

    a = Agent(session, PROFILE, factory=Local)
    a.config = a.config.model_copy(update={"turn_limit": turns})
    return a


@pytest.mark.parametrize("reason", ["automatic", "voluntary", "repetition", "resume", "server overflow"])
async def test_unconsumed_round_survives_rebuild_restart_and_overflow(session: Session, reason: str):
    store = session.store
    await player(session, [result()], []).run()
    assert "key=a" not in session.screen.text
    store.close()
    db = Store(store.directory)
    session.store = db
    try:
        w = Window(db, PROFILE)
        w.rebuild(db.config, session.screen, reason, small=reason == "server overflow")
        assert w.messages[-2]["reasoning_content"] == "earlier model output"
        assert "key=a" in w.messages[-1]["content"]
        assert w.messages[-1]["tool_call_id"] == "t"
        assert len(open_mail(db)) == 1
        requests = []
        await player(session, [ValueError("context length exceeded"), result("observe", {"first": 1})], requests).run()
        assert len(requests) == 2 and all("key=a" in r for r in requests)
        assert all(e["body"]["name"] != "play" for e, _ in open_mail(db))
        assert db.stats["keys"] == 2
    finally:
        db.close()


async def test_voluntary_reset_same_response_preserves_all_results(session: Session):
    session.store.put("note", "record", "REPORT-90210")
    first = result("memory", {"action": "read", "name": "record"})
    first["calls"].append({"id": "voluntary", "name": "compact", "arguments": encode({"summary": "our next plan"})})
    requests = []
    await player(session, [first, result()], requests, 2).run()
    assert "REPORT-90210" in requests[1] and "our next plan" in requests[1]
    assert requests[1].count("tool_call_id") == 2


async def test_automatic_threshold_includes_result_that_crossed_it(session: Session):
    first = result()
    first["usage"]["prompt"] = 31000
    requests = []
    await player(session, [first, result("observe", {"first": 1})], requests, 2).run()
    assert "key=a" in requests[1] and session.store.stats["resets"] == 1


async def test_cancel_and_truncated_completion_do_not_consume_message_or_result(session: Session):
    db = session.store
    db.record("message", {"text": "wait exactly once"})
    requests = []
    await player(session, [result(finish="length")], requests).run()
    assert db.stats["keys"] == 0 and open_mail(db)[0][0]["kind"] == "message"
    pending = asyncio.Event()

    class Slow(Inference):
        async def generate(self, messages, config, emit):
            pending.set()
            await asyncio.Future()
            raise AssertionError()

    a = Agent(session, PROFILE, factory=Slow)
    task = asyncio.create_task(a.run())
    await asyncio.wait_for(pending.wait(), 3)
    a.interrupt()
    await task
    await player(session, [result()], requests).run()
    assert "wait exactly once" in requests[-1]
    w = Window(db)
    w.rebuild(db.config, session.screen, "automatic")
    assert "wait exactly once" not in encode(w.messages)
    assert len(db.events(kind="message")) == 1


def test_paged_evidence_uses_committed_offsets_not_attempts(store: Store):
    config = Experiment(name="tiny", context=4096, max_tokens=512, memory_policy="handoff")
    body = {"output": "Ω" * 5000 + "LAST ROW", "final": "same screen"}
    event = store.record("result", {"name": "shell", "tool": 3, "output": body})
    raw = receipt(store.event(event))
    assert "LAST ROW" in Memory(action="receipt", at=event).run(store)["text"]
    frame = Screen(80, tuple("x" * 76 for _ in range(25)))
    seen = []
    for _ in range(32):
        if not open_mail(store):
            break
        start = open_mail(store)[0][1]
        w = Window(store)
        w.rebuild(config, frame, "automatic")
        again = Window(store)
        again.rebuild(config, frame, "server overflow", small=True)
        assert open_mail(store)[0][1] == start
        end = w.delivery.pages.get(str(event), len(raw))
        assert end > start and raw[start:end] in "\n".join(m["content"] for m in w.messages)
        seen.append(raw[start:end])
        store.record("ack_test", {}, state={"delivery": w.delivery.state()})
    assert "".join(seen) == raw and not open_mail(store)


async def test_interrupted_tool_is_never_reexecuted(session: Session):
    db = session.store
    db.record("tool", {"name": "play", "arguments": '{"keys":["x"]}'})
    db.record("input", {"key": "x", "origin": "agent"})
    requests = []
    await player(session, [result("observe", {"first": 1})], requests).run()
    assert "Outcome uncertain" in requests[0]
    assert db.stats["keys"] == 1 and len(db.events(kind="result")) == 2


async def test_extended_outage_never_retries_gameplay(session: Session, monkeypatch):
    requests = []
    a = player(
        session,
        [result(), *[httpx.ConnectError("down") for _ in range(36)], result("observe", {"first": 1})],
        requests,
        2,
    )
    delays = []

    async def wait(seconds):
        delays.append(seconds)

    monkeypatch.setattr(a, "wait", wait)
    await a.run()
    assert sum(delays) >= 1800 and max(delays) == 60
    assert len(set(requests[1:])) == 1
    assert session.store.stats["keys"] == 2 and session.store.stats["retries"] == 36


async def test_idle_timeout_resets_per_packet_and_overall_cap_is_separate():
    class Paced(Inference):
        async def packets(self, messages, config):
            for i in range(5):
                await asyncio.sleep(0.05)
                yield {"choices": [{"delta": {"content": "part"}, "finish_reason": "stop" if i == 4 else None}]}

    test = Paced(PROFILE.model_copy(update={"timeout": 0.17, "total_timeout": 2}))
    try:
        assert (await test.generate([], Experiment(name="stream"), lambda *_: None))["content"] == "part" * 5
        for idle, total in [(0.015, 2), (0.17, 0.09)]:
            test.profile = test.profile.model_copy(update={"timeout": idle, "total_timeout": total})
            with pytest.raises(TimeoutError):
                await test.generate([], Experiment(name="stream"), lambda *_: None)
    finally:
        await test.close()


async def test_inheritance_is_labelled_and_separate_from_scratch(settings: Settings):
    registry = Registry(settings)
    try:
        parent = registry.create(NewCampaign(config=Experiment(name="a")))
        parent.store.put("note", "scratchpad", "Day 40. Nine members.")
        parent.store.put("note", "knowledge/travel", "Check the route")
        parent.store.put("file", "software/map.py", {"text": "print(1)"})
        child = registry.create(
            NewCampaign(
                config=Experiment(name="b", prompt_mode="neutral"), inherit_from=parent.id, inherit_knowledge=True
            )
        )
        assert [i["name"] for i in child.store.items()] == ["knowledge/travel"]
        assert parent.id in Memory(action="read", name="knowledge/travel").run(child.store)["source"]
        assert "shell" not in system_text(child.store.config)
        assert "fictional" not in system_text(Experiment(name="r", system_prompt="Custom", prompt_mode="replace"))
        for why in ("initial", "automatic", "voluntary", "resume", "server overflow"):
            w = Window(child.store)
            w.rebuild(child.store.config, Screen(80, ("live",)), why, small=why == "server overflow")
            assert parent.id in encode(w.messages) and "Nine members" not in encode(w.messages)
    finally:
        await registry.close()


async def test_failed_version_validation_always_detaches(store: Store, monkeypatch):
    class Wrong:
        game = SimpleNamespace(pid=1)
        reattached = False
        closed = False

        def alive(self):
            return True

        async def read(self):
            return Screen(80, (lcs.TITLE,), title="LCS 4.12.680")

        async def close(self):
            self.closed = True

    opened = []

    async def connect(*_):
        t = Wrong()
        opened.append(t)
        return t

    monkeypatch.setattr(WindowsTerminal, "open", connect)
    session = Session(store)
    for _ in range(2):
        with pytest.raises(ValueError, match="Expected LCS"):
            await session.connect()
        assert not session.terminal and opened[-1].closed
    assert len(opened) == 2


async def test_intermediate_frames_can_be_read_without_new_input(session: Session, monkeypatch):
    db = session.store
    monkeypatch.setattr(session.terminal, "transitions", [(Screen(15, ("ephemeral",)), 0.02)], raising=False)
    plan = PlayRequest(keys=["abc"])
    await session.batch(plan, lambda: False)
    assert len(db.events(query="ephemeral", kind="screen")) == 3
    earlier = db.events(query="ephemeral", kind="screen")[0]["id"]
    observed = await Agent(session, PROFILE).dispatch("observe", {"at": earlier})
    assert "ephemeral" in observed["final"] and "key=c" in session.screen.text
    assert not (db.latest("screen") or {})["body"].get("transient")


async def test_literal_punctuation_and_feed_after_long_batch(session: Session):
    db = session.store
    s = db.record("message", {"text": "$ -> ***"})
    db.put("note", "scratchpad", "important")
    add_document(db, "a", "b" * 6000)
    assert len(Memory(action="read", name="docs/a/001").run(db)["text"]) == 6000
    outcome = await Agent(session, PROFILE).dispatch("play", {"keys": ["{squad}", "x" * 90]})
    assert outcome["sent"] == 97
    for query in ["$", "->", "***"]:
        assert db.events(query=query, kind="message")[0]["id"] == s
    assert s in [e["id"] for e in snapshot(db, db.last_id)["events"]]
