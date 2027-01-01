"""Opt-in integration tests. Work exclusively on disposable copies."""

import os
import shutil
import sys
import tempfile
import warnings
from pathlib import Path

import pytest

from lcs_harness import lcs
from lcs_harness.agent import Agent
from lcs_harness.campaign import Registry
from lcs_harness.config import Experiment, NewCampaign, Settings
from lcs_harness.procedures import Procedure, Step, compile_steps
from lcs_harness.screen import GameExited, expand_keys
from lcs_harness.session import Session
from lcs_harness.store import Store
from lcs_harness.windows import WindowsTerminal

pytestmark = pytest.mark.skipif(
    sys.platform != "win32" or not os.getenv("LCS_TEST_DIR"), reason="Set LCS_TEST_DIR for real LCS"
)


@pytest.fixture
def short_path():
    # Keep the game's own legacy I/O paths short, even under a deeply nested sandbox TEMP.
    work = Path(".tooling").resolve()
    work.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="lcs-", dir=work) as directory:
        yield Path(directory)


async def test_create_reattach_save_and_reload(short_path: Path):
    tmp_path = short_path
    source = Path(os.environ["LCS_TEST_DIR"])
    snapshot = {p.name: p.stat().st_mtime_ns for p in source.iterdir() if p.is_file()}
    lcs.stage(source, tmp_path / "game")
    store = Store(tmp_path)
    session = Session(store)
    game = tmp_path / "game" / lcs.EXECUTABLE
    try:
        await session.connect()
        assert lcs.TITLE in session.screen.text and session.screen.runs
        assert not list(game.parent.glob("*.dat"))
        for k in expand_keys(["Space", "Trial"]):
            await session.press(k, "operator")
        frame = session.screen
        assert frame.lines[2] == "Trial"
        with pytest.raises(ValueError, match="Return to base"):
            await session.stop()
        await session.detach()
        await session.connect()
        assert session.screen == frame
        assert isinstance(session.terminal, WindowsTerminal) and session.terminal.reattached
        # Some runs of 4.12.68 exit on founder acceptance. Exercise exactly the
        # agent's bounded startup recovery and require a real native save below.
        accept = compile_steps(Procedure(steps=[Step(keys=["Space"], guard=lcs.FOUNDER)]))
        for attempt in range(3):
            if attempt:
                for k in expand_keys(["Space", "Trial"]):
                    await session.press(k, "operator")
            for k in ["Enter", "Space", "Space", "Space"]:
                await session.press(k, "operator")
            assert lcs.startup_screen(session.screen) == "founder setup"
            result = await session.batch(accept, lambda: False)
            if "interrupted" not in result:
                break
            assert "founder setup" in result["interrupted"] and store.latest("exit")
            assert lcs.TITLE in session.screen.text
            warnings.warn(result["interrupted"], RuntimeWarning, stacklevel=2)
        assert "My Traumatic Childhood" in session.screen.text
        for k in [*(["a"] * 10), *(["Enter"] * 6)]:
            await session.press(k, "operator")
            if lcs.at_base(session.screen):
                break
        before = session.screen
        assert lcs.at_base(before)
        await session.stop()
        assert list(session.saves) == ["Trial.dat"]
        await session.connect()
        assert lcs.at_base(session.screen)
        assert before.lines[:3] == session.screen.lines[:3]
        assert store.latest("restore")
        await session.stop()
        assert WindowsTerminal.existing(game) is None
        assert snapshot == {p.name: p.stat().st_mtime_ns for p in source.iterdir() if p.is_file()}
    except GameExited:
        terminal = session.terminal
        assert isinstance(terminal, WindowsTerminal)
        print(
            session.screen.text,
            terminal.game.wait(5),
            (tmp_path / "game" / "gamelog.txt").read_text(encoding="cp1252", errors="replace")[-800:],
        )
        raise
    finally:
        await session.detach()
        if process := WindowsTerminal.existing(game):
            process.terminate()
            process.wait(5)
        store.close()


@pytest.mark.skipif(not os.getenv("LCS_TEST_SAVE"), reason="Pass --test-save for independent restoration")
async def test_existing_checkpoint_and_ambiguous_menu(short_path: Path, monkeypatch):
    async def never_infer(self):
        raise AssertionError("A save menu must not go to the agent")

    monkeypatch.setattr(Agent, "run", never_infer)
    source = Path(os.environ["LCS_TEST_SAVE"])
    original = source.read_bytes()
    settings = Settings(game_dir=Path(os.environ["LCS_TEST_DIR"]), data_dir=short_path)
    registry = Registry(settings)
    campaign = registry.create(NewCampaign(config=Experiment(name="Restore")))
    game = campaign.game
    exe = game.directory / lcs.EXECUTABLE
    try:
        shutil.copyfile(source, game.directory / "Trial.dat")
        await campaign.control("manual")
        assert lcs.at_base(game.screen)
        assert campaign.store.latest("restore")
        await campaign.control("stop")
        assert not WindowsTerminal.existing(exe)

        child = registry.create(NewCampaign(config=Experiment(name="Copy"), checkpoint_from=campaign.id))
        try:
            await child.control("manual")
            assert lcs.at_base(child.game.screen) and child.store.latest("restore")
            assert not child.store.items()
            player = Agent(child.game, settings.profile(child.store.config.profile))
            visit = await player.dispatch(
                "play",
                {
                    "keys": ["R", "1", "Enter", "Enter"],
                    "guard": "R - Review",
                    "checks": [{"at": 2, "expect": "Active Liberals"}],
                    "inspect": [2],
                    "after": "TAB - Next Squad",
                    "save_as": "roster",
                },
            )
            assert visit["sent"] == 4 and "Active Liberals" in visit["inspected"][0]["screen"]
            assert lcs.at_base(child.game.screen)
            before = child.store.last_id
            rehearsal = await player.dispatch(
                "procedure", {"action": "test", "at": visit["start_screen"], "name": "roster"}
            )
            assert rehearsal["matched_keys"] == 4 and rehearsal["sent"] == 0 and child.store.last_id == before
            repeat = await player.dispatch("procedure", {"action": "run", "name": "roster"})
            assert repeat["inspected"] == rehearsal["inspected"] == visit["inspected"]
            assert lcs.at_base(child.game.screen)
            await child.manual_keys(["s"])
            assert child.game.screen.cursor and "slogan?" in child.game.screen.text
            last_key = child.store.latest("input")
            with pytest.raises(ValueError, match="Return to base"):
                await child.control("stop")
            assert child.store.latest("input") == last_key
            await child.control("manual")
            await child.manual_keys(["Trial", "Enter"])
            assert lcs.at_base(child.game.screen)
            await child.control("stop")
        finally:
            if process := WindowsTerminal.existing(child.game.directory / lcs.EXECUTABLE):
                process.terminate()
                process.wait(5)

        shutil.copyfile(source, game.directory / "Second.dat")
        for _ in range(2):
            with pytest.raises(ValueError, match="Multiple saves"):
                await campaign.control("resume")
            assert campaign.status == "paused" and campaign.agent is None
        await campaign.control("manual")
        assert lcs.TITLE in game.screen.text
        await campaign.manual_keys(["Space"])
        assert game.screen.lines[0].startswith(lcs.LOAD)
        await campaign.control("stop")
        assert source.read_bytes() == original
    finally:
        await registry.close()
        if process := WindowsTerminal.existing(exe):
            process.terminate()
            process.wait(5)
