import json
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st
from pydantic import ValidationError

from lcs_harness.campaign import Campaign, Registry
from lcs_harness.config import Experiment, NewCampaign, Profile, Settings
from lcs_harness.context import LoopGuard, Window, memory_index, user
from lcs_harness.memory import Memory, add_document
from lcs_harness.screen import Screen
from lcs_harness.store import Store, catalog


def test_revisions_persist_and_history_finds_deleted(store: Store):
    first = Memory(action="write", text="Réseau\nphase one").run(store)["revision"]
    Memory(action="append", text="!").run(store)
    last = Memory(action="replace", query="one", text="two").run(store)["revision"]
    assert Memory(action="search", query="two").run(store)["count"] == 1
    assert Memory(action="read", offset=7).run(store)["text"].endswith("two!")
    with pytest.raises(ValueError):
        Memory(action="replace", query="e", text="x").run(store)
    Memory(action="delete").run(store)
    assert store.item("note", "scratchpad") is None
    assert store.items() == []
    assert store.items(first)[0]["value"].endswith("one")
    assert store.items(last)[0]["value"].endswith("two!")
    store.close()
    new = Store(store.directory)
    try:
        assert new.items() == []
        recent = new.events(query="Réseau", limit=2)
        assert len(recent) == 2 and recent[0]["id"] == last
        assert new.events(query="one", before=recent[-1]["id"])[0]["id"] == first
        assert Memory(action="history", query="phase two").run(new)["matches"]
        assert not new.events(query='" OR *')
        info = catalog(store.directory / "history.sqlite3")
        assert info["config"]["name"] == "test"
    finally:
        new.close()


def test_document_read_paging_and_protection(store: Store):
    add_document(store, "reference", "A" * 5000 + "B" * 1600)
    assert len(store.items()) == 2
    assert Memory(action="read", name="docs/reference/001", offset=5000).run(store)["text"] == "B" * 1000
    assert Memory(action="list", query="docs/").run(store)["count"] == 2
    for action in ("append", "replace", "write", "delete"):
        with pytest.raises(ValueError):
            Memory.model_validate({"action": action, "name": "docs/reference/001"}).run(store)
    with pytest.raises(ValueError):
        Memory(action="read", name=" other ").run(store)


async def test_campaign_isolation_reopen_inherit_selectively(settings: Settings):
    registry = Registry(settings)
    try:
        campaign = registry.create(NewCampaign(config=Experiment(name="A"), manual=True, documents="pilot notes"))
        store = campaign.store
        assert not list((store.directory / "game").glob("*.dat"))
        assert not (store.directory / "game" / "art" / "ogg").exists()
        assert store.item("document", "docs/manual/001") == "guide material"
        store.put("note", "scratchpad", "learned")
        store.put("file", "software/setup.py", {"text": "print(1)"})
        store.put("file", "state.json", {"text": "1"})
        b = registry.create(NewCampaign(config=Experiment(name="B"), inherit_from=campaign.id, inherit_notes=True))
        c = registry.create(NewCampaign(config=Experiment(name="C"), inherit_from=campaign.id, inherit_software=True))
        assert [i["name"] for i in b.store.items()] == ["scratchpad"]
        assert [i["name"] for i in c.store.items()] == ["software/setup.py"]
        assert len(registry.entries()) == 3
        store.put("note", "scratchpad", "different")
        with pytest.raises(ValueError):
            Campaign(settings, store.directory)
        with pytest.raises(KeyError):
            registry.get("../bad")
        await registry.close()
        assert registry.get(b.id).store.item("note", "scratchpad") == "learned"
        assert registry.get(c.id).store.item("file", "software/setup.py")["text"] == "print(1)"
    finally:
        await registry.close()


async def test_checkpoint_copies_are_independent_of_inheritance(settings: Settings):
    registry = Registry(settings)
    try:
        original = registry.create(NewCampaign(config=Experiment(name="Source")))
        original.store.put("note", "scratchpad", "do not copy")
        child = NewCampaign(config=Experiment(name="Test"), checkpoint_from=original.id)
        with pytest.raises(ValueError, match="Stop the source"):
            registry.create(child)
        original.transition("stopped")
        with pytest.raises(ValueError, match="exactly one"):
            registry.create(child)
        source = original.game.directory / "Sample.dat"
        source.write_bytes(b"native checkpoint")
        assert registry.entries()[0]["can_copy_save"]
        first = registry.create(child)
        second = registry.create(child.model_copy(update={"inherit_from": original.id, "inherit_notes": True}))
        assert first.store.get("mode")["checkpoint_sha256"] == second.store.get("mode")["checkpoint_sha256"]
        assert not first.store.items() and second.store.item("note", "scratchpad") == "do not copy"
        assert first.info()["saves"] == ["Sample.dat"]
        assert first.store.stats["keys"] == 0 and first.store.stats["turns"] == 0
        (first.game.directory / source.name).write_bytes(b"changed")
        assert source.read_bytes() == (second.game.directory / source.name).read_bytes() == b"native checkpoint"
        (original.game.directory / "Other.dat").write_bytes(b"another save")
        with pytest.raises(ValueError, match="exactly one"):
            registry.create(child)
        assert len(registry.entries()) == 3
    finally:
        await registry.close()


def test_context_rebuild_discards_private_fields_and_keeps_retrieval_and_operator(store: Store):
    config = Experiment(name="A", context=8192, objective="A new goal")
    store.put("note", "scratchpad", "Check the roster")
    store.put("file", "software/Assign.py", {"text": "pass"})
    store.record("message", {"text": "Switch tasks"})
    store.record("result", {"name": "observe", "output": {"final": "large" * 1000}, "args": "{}"})
    screen = Screen(20, ("current game",))
    w = Window(store)
    w.prepare(config, screen)
    w.messages.append(user("X" * 9000))
    w.account({"prompt": 5400})
    w.prepare(config, screen)
    assert w.warned and w.messages[-1]["content"].startswith("Context nearly")
    w.messages.append(user("Z" * 6000))
    w.prepare(config, screen)
    assert store.stats["resets"] == 1 and len(w.messages) == 2
    fresh = json.dumps(w.messages)
    for value in ("A new goal", "Check the roster", "Assign", "Switch tasks", "observe", "current game"):
        assert value in fresh
    assert "large" not in fresh and "XXX" not in fresh
    w.rebuild(config, screen, "voluntary", "Start here")
    w.rebuild(config, screen, "automatic")
    assert "Start here" in w.messages[1]["content"]


def test_complete_tool_pairs_without_reasoning(store: Store):
    w = Window(store)
    w.reply(
        "",
        [{"name": "play", "arguments": "{}", "id": "one"}, {"name": "observe", "arguments": "{}", "id": "two"}],
        ["ok", "done"],
    )
    assert [m["role"] for m in w.messages] == ["assistant", "tool", "tool"]
    assert [m["tool_call_id"] for m in w.messages[1:]] == ["one", "two"]


def test_workspace_files_stay_discoverable_as_memory_grows(store: Store):
    store.put("file", "software/roster.py", {"text": "pass"})
    for n in range(36):
        store.put("note", f"day/{n}", "done")
    add_document(store, "reference", "long reference")
    index = memory_index(store)
    assert index.startswith("file software/roster.py")
    assert "day/35" in index and "38 total entries" in index


def test_history_separates_partial_reasoning_from_agent_context(store: Store):
    store.record("partial", {"content": "answer", "reasoning": "unpublished thoughts", "call": ""})
    assert store.events(query="unpublished")[0]["body"]["reasoning"] == "unpublished thoughts"
    result = Memory(action="history", query="answer").run(store)
    assert "answer" in result["matches"][0]["excerpt"]
    assert "unpublished" not in json.dumps(result)


@given(st.integers(1, 6))
def test_repeated_cycles_escalate_and_changing_screen_is_progress(period):
    guard = LoopGuard()
    alerts = {guard.track(str(i % period), Screen(10, (str(i % period),)), True) for i in range(8 * period)}
    assert alerts.issuperset({"warn", "reset", "pause"})
    fresh = LoopGuard()
    assert not any(fresh.track("same", Screen(12, (str(i),)), True) for i in range(40))


def test_settings_strict_file_profiles_and_secrets(tmp_path: Path, monkeypatch):
    path = tmp_path / "local.toml"
    path.write_text(
        'data_dir="runs"\n[profiles.lab]\nbase_url="http://localhost:7777/v1/"\nmodel="mock"\nkey_env="TEST_TOKEN"'
    )
    settings = Settings.load(path)
    assert "llama.cpp" in settings.profiles and settings.data_dir == tmp_path / "runs"
    p = settings.profile("lab")
    assert p.base_url.endswith("/v1")
    monkeypatch.delenv("TEST_TOKEN", raising=False)
    with pytest.raises(ValueError):
        p.key()
    monkeypatch.setenv("TEST_TOKEN", "secret value")
    assert p.key() == "secret value" and p.key() not in p.model_dump_json()
    with pytest.raises(ValidationError):
        Profile(base_url="http://key@localhost/v1", model="a")
    with pytest.raises(ValidationError):
        Profile(base_url="http://localhost", model="a", extra_body={"messages": []})
    with pytest.raises(ValidationError):
        Experiment(name="underbudget", context=4096, max_tokens=3000)


def test_game_dir_is_local_and_explicit_setting_wins(tmp_path: Path, monkeypatch):
    config = tmp_path / "test.toml"
    monkeypatch.delenv("LCS_GAME_DIR", raising=False)
    assert Settings.load(config).game_dir is None
    monkeypatch.setenv("LCS_GAME_DIR", str(tmp_path))
    assert Settings.load(config).game_dir == tmp_path
    config.write_text("game_dir = 'local-game'")
    assert Settings.load(config).game_dir == tmp_path / "local-game"


def test_varying_actions_on_stale_screens_and_new_observations():
    guard = LoopGuard()
    alert = []
    for turn in range(1, 65):
        signal = guard.track(f"try {turn}", Screen(10, (str(turn % 3),)), True, new_grid=False)
        if signal:
            alert.append((turn, signal))
    assert alert == [(16, "warn"), (32, "reset"), (64, "pause")]
    assert guard.track("next", Screen(10, ("new item",)), True, new_grid=True) == ""
    assert guard.stale == 0


def test_restored_window_warns_about_native_rollback(store: Store):
    store.record("restore", {"name": "Trial", "checkpoint": 3})
    window = Window(store)
    window.rebuild(store.config, Screen(12, ("current game",)), "resume")
    assert "ahead of the game" in window.messages[1]["content"]
