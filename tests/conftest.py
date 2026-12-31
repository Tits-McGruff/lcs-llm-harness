from collections.abc import Iterator
from pathlib import Path

import pytest

from lcs_harness.config import Experiment, Settings
from lcs_harness.screen import Screen
from lcs_harness.session import Session
from lcs_harness.store import Store


class ToyTerminal:
    def __init__(self):
        self.keys: list[str] = []
        self.open = True
        self.frame = Screen(30, ("Roster", "A - Ada", "B - Bob"))

    def alive(self) -> bool:
        return self.open

    async def press(self, key: str) -> Screen:
        self.keys.append(key)
        self.frame = Screen(30, ("Roster", f"key={key}", "B - Bob"))
        return self.frame

    async def read(self) -> Screen:
        return self.frame

    async def close(self) -> None:
        self.open = False


@pytest.fixture
def store(tmp_path: Path) -> Iterator[Store]:
    db = Store(tmp_path)
    db.record("created", {}, state={"config": Experiment(name="test", delay=0).model_dump()})
    try:
        yield db
    finally:
        db.close()


@pytest.fixture
def session(store: Store) -> Session:
    session = Session(store)
    t = ToyTerminal()
    session.terminal = t
    session.record(t.frame, "launch")
    return session


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    source = tmp_path / "source"
    (source / "art" / "ogg").mkdir(parents=True)
    (source / "art" / "newgame").mkdir()
    (source / "docs").mkdir()
    for name in [
        "crimesquad.exe",
        "pdcurses.dll",
        "SDL2.dll",
        "SDL2_mixer.dll",
        "art/newspic.cpc",
        "art/newgame/founderQuestions.txt",
        "personal.dat",
        "art/ogg/file.ogg",
        "gamelog.txt",
        "docs/CrimeSquadManual.txt",
    ]:
        (source / name).write_bytes(b"guide material")
    return Settings(game_dir=source, data_dir=tmp_path / "data")
