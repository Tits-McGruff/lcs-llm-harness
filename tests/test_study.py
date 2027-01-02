import asyncio
from pathlib import Path

import pytest
from pydantic import ValidationError

from lcs_harness.campaign import Registry
from lcs_harness.config import Settings
from lcs_harness.inference import Inference, Output
from lcs_harness.screen import Screen
from lcs_harness.session import Session
from lcs_harness.store import encode
from lcs_harness.study import Study, Trial, initialize, load


def plan(**limits) -> Study:
    return Study.model_validate(
        {
            "name": "mini",
            "budget": {"turns": 3, "output": 512, "seconds": 10, **limits},
            "arms": [{"label": a, "campaign": {"config": {"name": "mini", "delay": 0}}} for a in ["A", "B"]],
            "seeds": [1, 2],
        }
    )


def test_freeze_and_counterbalance(tmp_path: Path):
    study = plan()
    initialize(tmp_path, study)
    initialize(tmp_path, study)
    assert [name for name, _, _ in study.schedule()] == ["001-A", "001-B", "002-B", "002-A"]
    with pytest.raises(ValueError, match="Settings changed"):
        initialize(tmp_path, plan(keys=4))
    with pytest.raises(ValidationError):
        Study.model_validate(study.model_dump() | {"seeds": [1, 1]})
    study.arms[0].inherit_trial = "B"
    with pytest.raises(ValidationError, match="parent"):
        Study.model_validate(study.model_dump())


@pytest.fixture
def simulate(monkeypatch):
    class Terminal:
        frame = Screen(30, ("Roster", "A - Ada", "B - Bob"))

        def alive(self):
            return True

        async def read(self):
            return self.frame

        async def press(self, key):
            self.frame = Screen(30, ("Roster", key, "B - Bob"))
            return self.frame

        async def close(self):
            pass

    async def connect(self: Session):
        if not self.terminal:
            self.terminal = Terminal()
            self.record(self.terminal.frame, "launch")

    requests = []

    async def generate(self, messages, config, emit):
        requests.append(config.max_tokens)
        o = Output(emit)
        call = {"id": "a", "function": {"name": "play", "arguments": encode({"keys": ["a", "b"]})}}
        o.feed(
            {
                "usage": {"completion_tokens": 64, "prompt_tokens": 1800},
                "choices": [{"finish_reason": "tool_calls", "delta": {"tool_calls": [call]}}],
            }
        )
        return o.result(messages)

    monkeypatch.setattr(Session, "connect", connect)
    monkeypatch.setattr(Inference, "generate", generate)
    return requests


@pytest.mark.parametrize(
    ("limits", "n", "reason"), [({}, 3, "turn"), ({"keys": 3}, 2, "input"), ({"output": 128}, 2, "output")]
)
async def test_study_runs_once_and_resumes(settings: Settings, simulate, limits, n, reason):
    root = settings.data_dir / "experiment"
    study = plan(**limits)
    initialize(root, study)
    reg = Registry(settings)
    try:
        trial = Trial(reg, root, study, next(study.schedule())[0], 1, study.arms[0])
        record = await trial.play()
        assert record["state"] == "done"
        assert record["summary"]["reason"] == reason + " budget"
        assert record["summary"]["stats"]["keys"] == limits.get("keys", n * 2)
        assert record["summary"]["unconfirmed_inputs"] == []
        assert len(simulate) == n
        if "output" in limits:
            assert simulate == [128, 64]
        first = load(trial.directory / "report.json")
        assert first["trial"]["seed"] == 1
    finally:
        await reg.close()
    reg = Registry(settings)
    try:
        new = Trial(reg, root, study, "001-A", 1, study.arms[0])
        assert (await new.play()) == record
        assert len(simulate) == n
        assert first == load(new.directory / "report.json")
    finally:
        await reg.close()


async def test_operator_pause_owns_study(settings: Settings, simulate, monkeypatch):
    wait = asyncio.Event()

    async def stall(*_):
        wait.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(Inference, "generate", stall)
    study = plan()
    reg = Registry(settings)
    try:
        trial = Trial(reg, settings.data_dir / "tests", study, "001-A", 1, study.arms[0])
        task = asyncio.create_task(trial.play())
        await asyncio.wait_for(wait.wait(), 3)
        await trial.c.control("pause")
        assert (await asyncio.wait_for(task, 3))["state"] == "operator"
        assert (await trial.play())["state"] == "operator"
        assert not trial.c.store.latest("trial_end")
    finally:
        await reg.close()


@pytest.mark.parametrize(
    ("reason", "code", "agent_key", "expected"),
    [
        ("Game closed", 0, True, "premature_agent_exit"),
        ("Game closed", 0, False, "game_closed"),
        ("Game crashed", 1, True, "infrastructure_failure"),
        ("victory", None, False, "victory"),
        ("defeat", None, False, "defeat"),
        ("turn budget", None, False, "budget_exhausted"),
        ("Repeated identical output truncation.", None, False, "model_stalled"),
    ],
)
async def test_trial_end_distinguishes_exits_and_objectives(settings: Settings, reason, code, agent_key, expected):
    study = plan()
    reg = Registry(settings)
    try:
        trial = Trial(reg, settings.data_dir / "tests", study, "001-A", 1, study.arms[0])
        db = trial.c.store
        if code is not None:
            if agent_key:
                tool = db.record("tool", {"name": "shell", "arguments": "{}"})
                db.record("input", {"key": "X", "origin": "agent"})
                db.record("result", {"name": "shell", "tool": tool, "output": {"exit": True}})
            db.record("exit", {"code": code})
            trial.c.transition("stopped", reason)
        result = await trial.finish(reason)
        event = db.latest("trial_end")
        assert event and event["body"]["outcome"] == result["summary"]["outcome"] == expected
        assert (
            event["body"]["failed"]
            == (result["state"] == "failed")
            == (expected not in {"victory", "budget_exhausted"})
        )
        assert not result["summary"]["stats"].get("backend_failures")
    finally:
        await reg.close()


async def test_worker_failure_is_distinct_from_agent_exit(settings: Settings):
    study = plan()
    reg = Registry(settings)
    try:
        trial = Trial(reg, settings.data_dir / "tests", study, "001-A", 1, study.arms[0])
        result = await trial.finish("Worker unavailable", failed=True)
        assert result["state"] == "failed"
        summary = result["summary"]
        assert summary["outcome"] == "infrastructure_failure"
        assert summary["stats"]["backend_failures"] == summary["stats"]["infrastructure_failures"] == 1
    finally:
        await reg.close()


async def test_native_context_and_identity_must_match(settings: Settings, simulate):
    study = plan()
    reg = Registry(settings)
    try:
        trial = Trial(reg, settings.data_dir / "tests", study, "001-A", 1, study.arms[0])
        with pytest.raises(ValueError, match="allocation"):
            await trial.play(backend={"allocated_context": 8192})
        trial.c.store.record("backend", {"weights": "original"})
        with pytest.raises(ValueError, match="changed"):
            await trial.play(backend={"weights": "different"})
        assert not simulate
    finally:
        await reg.close()


async def test_resume_waits_for_study_worker_and_preserves_operator_pause(settings: Settings, simulate):
    r = Registry(settings)
    root = settings.data_dir / "pause"
    study = plan()
    try:
        t = Trial(r, root, study, "001-A", 1, study.arms[0])
        await t.c.control("manual")
        assert t.c.status == "manual" and not t.permit.is_set()
        assert await t.play() == {"state": "operator"} and not simulate
    finally:
        await r.close()
    r = Registry(settings)
    try:
        t = Trial(r, root, study, "001-A", 1, study.arms[0])
        assert (await t.play())["state"] == "operator"
        await t.c.control("resume")
        assert t.permit.is_set() and t.c.task is None
        assert (await t.play())["state"] == "done"
        assert len(simulate) == 3
    finally:
        await r.close()


async def test_study_closes_with_a_dashboard_stream_still_open(settings: Settings):
    import socket

    import httpx

    from lcs_harness.cli import access_token
    from scripts.study import dashboard

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    import contextlib

    async with contextlib.AsyncExitStack() as stack:
        client = await stack.enter_async_context(
            httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", trust_env=False)
        )
        async with asyncio.timeout(12), dashboard(settings, port) as registry:
            study = plan()
            trial = Trial(registry, settings.data_dir / "stream", study, "001-A", 1, study.arms[0])
            path = f"/api/campaigns/{trial.c.id}/live"
            response = await stack.enter_async_context(
                client.stream("GET", path, headers={"Authorization": "Bearer " + access_token(settings)})
            )
            assert response.status_code == 200
            lines = response.aiter_lines()
            assert "state" in await anext(lines)
        assert not registry.active
