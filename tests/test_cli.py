"""Command-line experiments use the same validation, isolation and controls as the dashboard."""

import asyncio
from pathlib import Path

import pytest

from lcs_harness.campaign import Campaign, Registry
from lcs_harness.cli import headless, parser, run_spec
from lcs_harness.config import Experiment, NewCampaign, Settings


def arguments(*options: str):
    return parser().parse_args(["run", *options])


def test_headless_profile_defaults_and_overrides(settings: Settings):
    plain = run_spec(settings, arguments("--profile", "Ollama"))
    assert plain and plain.config.model == settings.profile("Ollama").model
    assert plain.config.context == settings.profile("Ollama").context
    assert plain.config.temperature == Experiment(name="Default").temperature
    assert not plain.inherit_from and not plain.manual and not plain.documents
    advanced = run_spec(
        settings,
        arguments(
            "--profile",
            "LM Studio",
            "--name",
            "Repeat visit",
            "--objective",
            "Check the roster",
            "--model",
            "example-model",
            "--context",
            "12288",
            "--max-tokens",
            "900",
            "--reasoning",
            "off",
            "--top-p",
            "0.95",
            "--temperature",
            "0",
            "--delay",
            "0.05",
            "--system-prompt",
            "Use short notes",
            "--turns",
            "24",
        ),
    )
    assert advanced
    assert advanced.config == Experiment(
        profile="LM Studio",
        name="Repeat visit",
        objective="Check the roster",
        model="example-model",
        context=12288,
        max_tokens=900,
        reasoning="off",
        top_p=0.95,
        temperature=0,
        delay=0.05,
        system_prompt="Use short notes",
        turn_limit=24,
    )


@pytest.mark.parametrize("mode", ["notes", "software", "both"])
def test_choose_knowledge_independently_of_checkpoint(settings: Settings, tmp_path: Path, mode: str):
    extra = tmp_path / "guide.txt"
    extra.write_text("Check the menu.", encoding="utf-8-sig")
    spec = run_spec(
        settings,
        arguments(
            "--checkpoint-from",
            "save",
            "--inherit-from",
            "player",
            "--inherit",
            mode,
            "--manual",
            "--documents",
            str(extra),
        ),
    )
    assert spec and spec.checkpoint_from == "save" and spec.inherit_from == "player"
    assert spec.inherit_notes == (mode != "software") and spec.inherit_software == (mode != "notes")
    assert spec.manual and spec.documents == "Check the menu."


@pytest.mark.parametrize(
    "opts",
    [
        ["--resume", "run", "--checkpoint-from", "save"],
        ["--resume", "run", "--objective", "override"],
        ["--resume", "run", "--temperature", "0"],
        ["--inherit-from", "run"],
        ["--inherit", "both"],
        ["--delay", "-1"],
        ["--context", "0"],
    ],
)
def test_reject_ambiguous_or_invalid_options(settings: Settings, opts: list[str]):
    with pytest.raises(ValueError):
        run_spec(settings, arguments(*opts))


async def test_headless_create_and_resume_use_the_same_journal(settings: Settings, monkeypatch, capsys):
    async def control(self: Campaign, action: str):
        assert action == "start"
        self.transition("paused", f"Reached {self.store.config.turn_limit} turns in this run.")
        self.task = asyncio.create_task(asyncio.sleep(0))

    monkeypatch.setattr(Campaign, "control", control)
    reg = Registry(settings)
    parent = reg.create(NewCampaign(config=Experiment(name="Parent")))
    parent.store.put("file", "software/visit.py", {"text": "print(2)"})
    parent.store.put("note", "private", "Keep separate")
    await reg.close()
    cmd = arguments("--name", "New", "--inherit-from", parent.id, "--inherit", "software", "--turns", "4")
    assert await headless(settings, cmd) == 0
    ident = capsys.readouterr().out.splitlines()[0].split()[-1]
    assert await headless(settings, arguments("--resume", ident, "--turns", "3")) == 0
    run = reg.get(ident)
    try:
        assert run.store.config.name == "New" and run.store.config.turn_limit == 3
        assert run.store.item("file", "software/visit.py") and not run.store.item("note", "private")
        assert run.reason == "Reached 3 turns in this run."
    finally:
        await reg.close()


def test_second_launch_checks_only_configured_loopback(settings: Settings, tmp_path: Path, monkeypatch):
    import httpx
    from filelock import FileLock

    from lcs_harness import cli

    settings.data_dir.mkdir(exist_ok=True, parents=True)
    monkeypatch.setenv("LCS_HARNESS_TOKEN", "fixture")
    monkeypatch.setattr(cli, "STATIC", tmp_path)
    (tmp_path / "app.js").touch()
    settings.dashboard.host = "0.0.0.0"
    settings.dashboard.port = 18765
    opened = []
    checked = []
    monkeypatch.setattr(cli.webbrowser, "open", opened.append)

    def existing(self, url, *, headers):
        checked.append((url, headers["Authorization"]))
        return httpx.Response(200, json={"profiles": ["local"]})

    monkeypatch.setattr(httpx.Client, "get", existing)
    with FileLock(settings.data_dir / ".server.lock"):
        for options in (["--open", "--no-open"], ["--open"]):
            cli.serve(settings, parser().parse_args(["serve", *options]))
        for options in (["--port", "18766"], ["--host", "192.0.2.1"]):
            with pytest.raises(ValueError, match="already running"):
                cli.serve(settings, parser().parse_args(["serve", "--open", *options]))
    assert opened == ["http://127.0.0.1:18765/#token=fixture"]
    assert checked == [("http://127.0.0.1:18765/api/setup", "Bearer fixture")] * 2
