"""Measurement boundaries, paired trials, model probes and evidence quality."""

import json
from pathlib import Path
from typing import ClassVar

import httpx
import pytest

from lcs_harness.assessment import measure, samples
from lcs_harness.config import Experiment, Profile
from lcs_harness.evaluate import audit_evidence, score
from lcs_harness.qualification import digest, template
from lcs_harness.store import Store, encode
from scripts.qualify import run_when_idle
from scripts.study import comparison


def test_wait_for_lease_only_retries_busy(tmp_path: Path, monkeypatch):
    class Busy(RuntimeError):
        pass

    class Adapter:
        states: ClassVar[list[str]] = []
        attempts = 0

        @classmethod
        def run_case(cls, config, model, folder, operation):
            cls.attempts += 1
            if cls.attempts < 2:
                raise Busy()
            if cls.attempts == 3:
                raise RuntimeError("RAM headroom")
            return {"ok": True}

        @classmethod
        def write_json(cls, path, data):
            cls.states.append(data["state"])

    monkeypatch.setattr("time.sleep", lambda _: None)
    assert run_when_idle(Adapter, {"config": ""}, {}, tmp_path, None, 5) == {"ok": True}
    assert Adapter.states == ["waiting for lease", "loading"]
    with pytest.raises(RuntimeError, match="RAM headroom"):
        run_when_idle(Adapter, {"config": ""}, {}, tmp_path, None, 5)
    Adapter.attempts = 0
    with pytest.raises(SystemExit, match="Rerun"):
        run_when_idle(Adapter, {"config": ""}, {}, tmp_path, None, 0)
    assert not (tmp_path / "result.json").exists()


async def test_template_checks_both_continuation_and_user_boundary(monkeypatch):
    def serve(request):
        if request.url.path == "/props":
            return httpx.Response(200, json={"chat_template": "v1", "default_generation_settings": {"n_ctx": 32000}})
        if request.url.path == "/slots":
            return httpx.Response(200, json=[{"n_ctx": 16000}])
        messages = json.loads(request.content)["messages"]
        text = messages[2]["content"]
        if messages[-1]["role"] == "tool":
            text += messages[1].get("reasoning_content", "")
        return httpx.Response(200, json={"prompt": text})

    client = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: client(**kwargs, transport=httpx.MockTransport(serve)))
    result = await template(Profile(model="m", base_url="http://test/v1"), Experiment(name="test"))
    assert result["server_context"] == 32000 and result["slot_contexts"] == [16000]
    renders = result["renders"]
    assert renders["reasoning_content"]["reasoning_visible"]
    assert not renders["reasoning_content_then_user"]["reasoning_visible"]
    assert all(r["receipt_visible"] for r in renders.values())


def test_warm_and_cold_context_costs_are_separate():
    events = []

    def add(kind, data):
        events.append((len(events) + 1, 10 + len(events), kind, encode(data)))

    def generate(evaluated):
        add(
            "assistant",
            {
                "finish": "stop",
                "usage": {
                    "prompt": 100,
                    "completion": 4,
                    "cached": 100 - evaluated,
                    "cache_reported": True,
                    "evaluated": evaluated,
                    "first_token_seconds": 0.4,
                },
            },
        )

    add("trial", {})
    add("backend", {})
    generate(100)
    generate(8)
    add("compaction", {"reason": "automatic"})
    generate(76)
    add("partial", {"reasoning": "incomplete"})
    add("backend", {})
    add("compaction", {"reason": "resume"})
    generate(100)
    add("trial_end", {"reason": "time", "active_seconds": 5.0})
    generate(33)
    r = score(events, 50, True)
    assert r["wall_seconds"] == 10 and r["active_seconds"] == 5
    assert r["stats"]["partial_responses"] == 1 and r["stats"]["turns"] == 4
    assert r["prefill"]["initial"]["cache_fraction"] == 0
    assert r["prefill"]["steady"]["mean_evaluated"] == 8
    assert r["prefill"]["after_reset"]["mean_evaluated"] == 76
    assert r["prefill"]["backend_restart"]["mean_evaluated"] == 100


def test_correlate_roster_with_distinct_dated_ledger_changes():
    base = {"view": "base", "date": "2010-05-02", "money": 312}
    review = {"view": "review", "active": 1}
    roster = {"view": "roster", "names": ["Robin"]}
    views = [{**v, "id": i} for i, v in enumerate((base, review, roster, review, base))]
    output = "Active count 1 Money $312 Robin"
    records = [(7, "2010-05-01 " + output), (8, "2010-05-02 " + output)]
    cmd = {"screens": views, "records": records}
    execution = {"exit_code": 0, "output": output}
    valid = audit_evidence(cmd, execution, 9)
    assert valid and valid["complete"] and valid["record_events"] == [8]
    for fake in ("No member", "Inactive 1 Money $312 Robin", "Active 1 Money $3120 Robin", "Active 1 Money 312 Robins"):
        partial = audit_evidence(cmd, {**execution, "output": fake}, 9)
        assert partial and not partial["complete"]
    assert not audit_evidence(cmd, {**execution, "interrupted": "stop"}, 9)
    assert not audit_evidence({"screens": views[:-1]}, execution, 9)


@pytest.mark.parametrize("origin", ["shutdown", "operator", "agent"])
def test_save_audits_use_only_frozen_boundaries(store: Store, origin: str):
    path = store.directory / "history.sqlite3"
    store.record("checkpoint", {"archived": {"x.dat": "a" * 64}})
    with pytest.raises(ValueError, match="completed"):
        samples(path)
    store.record("trial_end", {"reason": "turns"})
    store.record("input", {"origin": origin, "key": "x"})
    store.record("checkpoint", {"archived": {"x.dat": "b" * 64}})
    store.record("exit", {})
    store.record("checkpoint", {"archived": {"x.dat": "c" * 64}})
    _, selected = samples(path)
    assert len(selected) == (2 if origin == "shutdown" else 1)
    assert bool(selected[-1]["save_and_quit"]) == (origin == "shutdown")
    inactive = {"trial": "trial", "state": "failed", "arm": "neutral", "seed": 4, "resources": {}}
    row = comparison(inactive)
    assert row["saved_change_active"] is None and row["active_per_wall_hour"] is None
    with pytest.raises(ValueError, match="digest differs"):
        measure({"screens_sha256": digest({"ok": 1}), "screens": {}})


def test_endpoint_labels_allow_tagged_model_and_archive(tmp_path: Path, monkeypatch):
    from lcs_harness.study import Study
    from scripts.plan import main

    file = tmp_path / "study.json"
    monkeypatch.setattr(
        "sys.argv",
        [
            "plan",
            str(file),
            "--design",
            "audit",
            "--models",
            "toy:medium=vendor/model:tag",
            "--checkpoint",
            "one",
            "--checkpoint-at",
            "3",
            "--successor",
            "two",
            "--successor-at",
            "7",
        ],
    )
    main()
    a, b = Study.model_validate_json(file.read_bytes()).arms
    assert a.campaign.config.reasoning == "medium" and a.campaign.config.model == "vendor/model:tag"
    assert a.campaign.checkpoint_at == 3 and b.campaign.checkpoint_at == 7 and b.campaign.inherit_software
    assert b.inherit_trial == a.label


def test_study_rejects_a_parent_save_change(settings):
    import asyncio

    from lcs_harness.campaign import Registry
    from lcs_harness.config import NewCampaign
    from lcs_harness.study import Study, Trial

    reg = Registry(settings)
    try:
        parent = reg.create(NewCampaign(config=Experiment(name="parent")))
        save = parent.game.directory / "test.dat"
        save.write_bytes(b"before")
        parent.transition("stopped", "saved")
        campaign = {"config": {"name": "one"}, "checkpoint_from": parent.id}
        plan = Study.model_validate(
            {
                "name": "demo",
                "arms": [{"label": "a", "campaign": campaign}],
                "budget": {"seconds": 1, "turns": 1, "output": 100},
                "seeds": [1, 2],
            }
        )
        Trial(reg, settings.data_dir, plan, "001-a", 1, plan.arms[0])
        save.write_bytes(b"after")
        with pytest.raises(ValueError, match="Source save changed"):
            Trial(reg, settings.data_dir, plan, "002-a", 2, plan.arms[0])
    finally:
        asyncio.run(reg.close())
