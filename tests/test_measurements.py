import hashlib

import pytest

from lcs_harness import checkpoints, lcs
from lcs_harness.campaign import Registry
from lcs_harness.config import Experiment, NewCampaign, Profile, Settings
from lcs_harness.evaluate import report
from lcs_harness.progress import observe
from lcs_harness.provenance import manifest
from lcs_harness.screen import Screen
from lcs_harness.session import Session
from lcs_harness.store import Store, encode


def mock_grid(title, **fields):
    rows = [""] * 25
    rows[0] = title
    for index, value in fields.items():
        rows[int(index[1:])] = value
    return Screen(80, tuple(rows))


def base(day=1, money=100):
    return mock_grid(
        f"Home, Jan. {day}, 2009                     Money: {money}",
        r2="1 Alex",
        r3="2",
        r8="TAB - Next Squad",
        r22="FREE SPEECH",
        r23=lcs.BASE,
    )


def review(active):
    return mock_grid(
        "Review your Liberals and Assemble Squads",
        r1="SQUAD NAME",
        r3=f"1 - Active Liberals ({active})",
        r7="5 - Sleepers (2)",
        r8="6 - The Dead (0)",
    )


def test_victory_requires_agenda_evidence_and_tracks_elected_institutions():
    assert not observe(mock_grid("* * * VICTORY * * *"))
    assert not observe(mock_grid("The Triumph of the Liberal Agenda"))
    assert observe(
        mock_grid("The Triumph of the Liberal Agenda", r23="The country has achieved Elite Liberal status!")
    ) == {"view": "ending", "outcome": "victory", "level": "elite"}
    positions = {"r" + str(14 + i): "◄─O───►test " * 3 for i in range(7)}
    sample = mock_grid(
        "The Status of the Liberal Agenda",
        r2="GENERAL SUMMARY",
        r10="House: 25Lib+, 20Lib,",
        r11="Senate: 3Lib+",
        r21="◄O────►",
        r23="Elite Liberal",
        **positions,
    )
    measured = observe(Screen(80, sample.lines, ((23, 0, 13, 10), (4, 60, 8, 10), (5, 25, 8, 10), (6, 25, 8, 9))))
    assert measured["elite_laws"] == 1 and measured["law_steps_remaining"] == 21
    assert measured["court_elite"] == measured["executive_elite"] == 1
    assert measured["house_elite"] == 25 and measured["senate_elite"] == 3
    assert "active" not in observe(base()) and observe(base())["squad_visible"] == 1
    assert observe(review(12))["active"] == 12


def test_offline_scoring_uses_real_screens_not_claims_or_transitions(session: Session):
    db = session.store
    db.record("message", {"text": "We won!"})
    db.record("screen", {"screen": review(99).as_dict(), "transient": True, "origin": "agent"})
    for grid in [base(), review(1), base(2, 200), review(3)]:
        session.record(grid, "agent")
    db.record("trial_end", {"reason": "budget", "active_seconds": 120})
    session.record(review(4), "operator")
    first = report(db.directory / "history.sqlite3")
    assert first["change"]["active"] == 2 and first["change"]["money"] == 100
    assert first["per_hour"]["money"] == 3000 and first["days"] == 1
    assert "victory" not in first["milestones"]
    assert db.get("progress")["review"]["active"] == 4
    assert "active_count_increased" in first["milestones"]
    assert first == report(db.directory / "history.sqlite3")


def test_recipe_contains_real_prompt_and_schema_without_secrets():
    p = Profile(
        base_url="http://localhost",
        model="test",
        key_env="PRIVATE_VAR",
        extra_body={"top_k": 22, "nested": {"access_token": "private-value"}},
    )
    cfg = Experiment(name="recipe", seed=6, system_prompt="Take your time", reasoning="on")
    d = manifest(cfg, p)
    assert d["request_parameters"]["extra_body"]["top_k"] == 22
    assert d["request_parameters"]["extra_body"]["seed"] == 6
    assert "private-value" not in encode(d) and "PRIVATE_VAR" not in encode(d)
    assert "Take your time" in d["system_prompt"] and d["tools"]
    assert len(d["harness"]["source_sha256"]) == 64


def test_request_evidence_digest_detects_mismatch(store: Store):
    messages = [{"role": "user", "content": "hello"}]
    digest = hashlib.sha256(encode(messages).encode()).hexdigest()
    store.record("request", {"shared_messages": 0, "append": messages, "sha256": digest})
    report(store.directory / "history.sqlite3")
    store.record("request", {"shared_messages": 1, "append": messages, "sha256": digest})
    with pytest.raises(ValueError, match="digest"):
        report(store.directory / "history.sqlite3")


async def test_archive_branches_and_memory_restore_keep_knowledge(settings: Settings):
    r = Registry(settings)
    try:
        parent = r.create(NewCampaign(config=Experiment(name="base")))
        db = parent.store
        db.record(
            "assistant",
            {"usage": {"estimated": True, "prompt": 1, "completion": 1, "generation_seconds": 1, "cached": 0}},
        )
        db.put("note", "scratchpad", "before")
        db.put("record", "roster", [1])
        saved = parent.game.directory / "Trial.dat"
        saved.write_bytes(b"first")
        parent.game.check_saves()
        mark = db.latest("checkpoint")
        assert mark
        saved.write_bytes(b"second")
        parent.game.check_saves()
        db.put("note", "scratchpad", "ahead")
        db.put("record", "roster", [2])
        db.put("note", "knowledge/map", "works")
        db.put("file", "software/move.py", {"code": "1"})
        child = r.create(
            NewCampaign(config=Experiment(name="branch"), checkpoint_from=parent.id, checkpoint_at=mark["id"])
        )
        assert (child.game.directory / "Trial.dat").read_bytes() == b"first"
        assert saved.read_bytes() == b"second"
        changed = checkpoints.restore_operational(db, mark)
        assert len(changed) == 2 and db.item("note", "scratchpad") == "before" and db.item("record", "roster") == [1]
        assert db.item("note", "knowledge/map") == "works" and db.item("file", "software/move.py")
        path, _ = checkpoints.selected(db, mark["id"])
        path.write_bytes(b"altered")
        with pytest.raises(ValueError, match="changed checkpoint"):
            checkpoints.selected(db, mark["id"])
    finally:
        await r.close()
