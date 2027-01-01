"""Live, replay, failure and isolation checks for the actual worker binary."""

import pytest

from lcs_harness.agent import Agent
from lcs_harness.campaign import Registry
from lcs_harness.config import Experiment, NewCampaign, Profile, Settings
from lcs_harness.program import Script, bounded, trigger
from lcs_harness.session import Session
from lcs_harness.store import encode

SAMPLE = """def read_names():
    return [line.split(' - ')[1] for line in screen().splitlines() if ' - ' in line]
names = read_names()
if 'Ada' in names:
    for letter in args['keys']:
        if 'Bob' not in screen():
            break
        play([letter], guard='Roster')
        put('last', {'letter': letter, 'members': names})
print('done')
get('last')
"""


def player(session):
    return Agent(session, Profile(model="test", base_url="http://localhost"))


async def test_python_uses_grid_branches_records_revisions_and_play(session: Session):
    agent = player(session)
    save = await agent.dispatch("script", {"action": "save", "code": SAMPLE, "name": "audit"})
    out = await agent.dispatch("script", {"action": "run", "name": "audit", "args": {"keys": ["a", "b"]}})
    assert "interrupted" not in out, out
    assert out["report"] == {"letter": "b", "members": ["Ada", "Bob"]} and out["log"].strip() == "done"
    assert session.store.item("record", "last") == out["report"]
    assert out["sent"] == session.store.stats["keys"] == 2
    assert out["revision"] == save["revision"]
    assert len(session.store.events(kind="record")) == 2


async def test_rehearse_live_draft_matches_exact_path_and_never_writes(session: Session):
    agent = player(session)
    at = session.frame_id
    await agent.dispatch("play", {"keys": ["ab"]})
    current = session.store.last_id
    spec = {"action": "test", "code": SAMPLE, "at": at, "args": {"keys": ["a", "b"]}}
    replay = await agent.dispatch("script", spec)
    assert "interrupted" not in replay, replay
    assert replay["matched_keys"] == 2 and replay["sent"] == 0 and replay["report"]["letter"] == "b"
    assert session.store.last_id == current and not session.store.item("record", "last")
    fail = await agent.dispatch("script", {**spec, "args": {"keys": ["a", "c"]}})
    assert "recording used" in fail["interrupted"] and fail["matched_keys"] == 1
    assert session.store.last_id == current


async def test_nested_scripts_and_guarded_procedures_share_limits(session: Session):
    a = player(session)
    db = session.store
    db.put("procedure", "visit", {"steps": [{"keys": ["x"], "guard": "Roster", "capture": {"first": 2, "last": 2}}]})
    db.put("script", "extract", {"code": """procedure('visit')['captures'][0]['lines'][0]"""})
    db.put("script", "parent", {"code": "[grid()['width'], run('extract')]"})
    out = await a.dispatch("script", {"action": "run", "name": "parent"})
    assert out.get("report") == [30, "key=x"], out
    db.put("script", "extract", {"code": "run('parent')"})
    bad = await a.dispatch("script", {"action": "run", "name": "parent"})
    assert "circular" in bad["interrupted"] and db.stats["keys"] == 1


@pytest.mark.parametrize(
    "code",
    [
        "open('any-file').read()",
        "import subprocess\nsubprocess.run(['ignored'])",
        "import socket\nsocket.socket()",
        "while True:\n    pass",
        "[1] * 100_000_000",
        "'x'*20000",
        "put('key','x'*20000)",
        "play('x',guard='missing')\nplay('y',guard='Roster')",
        "play(['x'*129], guard='Roster')",
        "for i in range(80):\n    screen()",
        "play('x')",
        "print('x'*8192)",
        "def broken(",
    ],
)
async def test_sandbox_aborts_without_unchecked_keys_or_records(session: Session, code):
    db = session.store
    db.put("script", "bounded", {"code": code})
    outcome = await player(session).dispatch("script", {"action": "run", "name": "bounded"})
    assert outcome.get("interrupted"), outcome
    assert not db.stats["keys"] and not db.latest("record")


async def test_sandbox_environment_has_no_ambient_credentials(session: Session, monkeypatch):
    monkeypatch.setenv("SANDBOX_MARKER", "private-marker")
    outcome = await player(session).dispatch(
        "script", {"action": "test", "code": "import os\nos.getenv('SANDBOX_MARKER')"}
    )
    assert "private-marker" not in encode(outcome)
    assert outcome.get("report") is None


async def test_trigger_persists_debit_suppresses_repeat_and_disarms_on_edit(session: Session):
    db = session.store
    agent = player(session)
    await agent.dispatch("script", {"action": "save", "name": "ledger", "code": "put('visits', get('visits',0)+1)"})
    await agent.dispatch("script", {"action": "arm", "name": "ledger", "when": "Roster", "times": 2})
    assert not trigger(db, session.screen)
    await session.press("q", "agent")
    await agent.fire()
    assert db.item("record", "visits") == 1 and not trigger(db, session.screen)
    assert db.get("armed")["ledger"]["times"] == 1
    await agent.dispatch("script", {"action": "save", "name": "ledger", "code": "False"})
    assert not db.get("armed")


async def test_pause_during_script_and_failure_prevent_later_effects(session: Session, monkeypatch):
    db = session.store
    agent = player(session)
    original = session.press

    async def cancel(key, origin):
        agent.interrupt()
        return await original(key, origin)

    monkeypatch.setattr(session, "press", cancel)
    db.put("script", "abort", {"code": "play('ab',guard='Roster')\nput('done',1)"})
    result = await agent.dispatch("script", {"action": "run", "name": "abort"})
    assert result.get("interrupted") and db.stats["keys"] == 1 and not db.item("record", "done")


async def test_transfer_software_without_records_or_triggers(settings: Settings):
    r = Registry(settings)
    try:
        parent = r.create(NewCampaign(config=Experiment(name="old")))
        parent.store.put("script", "audit", {"code": "1"})
        parent.store.put("record", "today", {"day": 10})
        parent.store.record("hook", {}, state={"armed": {"audit": {}}})
        child = r.create(NewCampaign(config=Experiment(name="new"), inherit_from=parent.id, inherit_procedures=True))
        assert child.store.item("script", "audit") == {"code": "1"}
        assert not child.store.get("armed") and not child.store.item("record", "today")
        assert Script(action="read", name="audit").name == "audit"
    finally:
        await r.close()


def test_bounded_accepts_only_json():
    for x in [(1j,), {None: "a"}, [object()], [float("inf")]]:
        with pytest.raises(ValueError):
            bounded(x)
