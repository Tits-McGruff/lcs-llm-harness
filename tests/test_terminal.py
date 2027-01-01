import pytest
from hypothesis import given
from hypothesis import strategies as st
from pydantic import ValidationError

from lcs_harness import lcs
from lcs_harness.procedures import Params, Procedure, Step, compile_steps, execute
from lcs_harness.screen import GameExited, Screen, expand_keys
from lcs_harness.session import Session


@given(st.lists(st.integers(0, 255), min_size=48, max_size=48))
def test_all_attribute_runs_are_lossless(attrs):
    screen = Screen.from_cells(8, 6, 8, "AB─XZZ  " * 6, attrs, (0, 0), "Title")
    restored = [7] * 48
    for y, x, n, a in screen.runs:
        assert 0 <= x < x + n <= 8
        restored[y * 8 + x : y * 8 + x + n] = [a] * n
    assert restored == attrs
    assert Screen.restore(screen.as_dict()) == screen
    assert screen.text.count("AB─XZZ") == 6


def test_stride_cursor_background_and_color_annotations():
    s = Screen.from_cells(3, 2, 5, "a  XX b YY", [7, 7, 0x24, 0, 0, 7, 0x401E, 7, 0, 0], (1, 1), "Title")
    assert s.text == "a\n b"
    assert "maroon on green 1:3" in s.describe()
    assert "navy on yellow 2:2" in s.describe()
    assert "cursor row 2 col 2" in s.describe()
    assert s.rows(2, 2).runs == ((0, 1, 1, 0xE1),)
    with pytest.raises(ValueError):
        s.rows(0, 1)


@given(st.text(alphabet=st.characters(min_codepoint=32, max_codepoint=126), min_size=1, max_size=128))
def test_literal_input_is_preserved(word):
    assert expand_keys(["text:" + word]) == list(word)


def test_aliases_and_budget():
    assert expand_keys(["TAB", "Escape", "aB", "SPACE", "text:Enter"]) == ["Tab", "Esc", "a", "B", "Space", *"Enter"]
    for keys in [[], [""], ["\n"], ["é"], ["x" * 129]]:
        with pytest.raises(ValueError):
            expand_keys(keys)


@pytest.mark.parametrize("key", ["/", "\\", ":", ".", "*", "Enter"])
def test_name_path_restrictions(key):
    with pytest.raises(ValueError):
        lcs.check_key(Screen(80, ("In what world", "Enter a name for the save file.", "CON")), key)


def plan(**step):
    return compile_steps(Procedure(steps=[Step(**step)]))


async def test_each_key_logged_but_display_is_selective(session: Session):
    result = await session.batch(plan(keys=["abc"], inspect=[2], checks=[{"at": 1, "expect": "key=a"}]), lambda: False)
    assert "key=c" in result["final"] and [i["key"] for i in result["inspected"]] == [2]
    assert "key=b" in result["inspected"][0]["screen"]
    assert session.store.stats["batches"] == 1 and session.store.stats["keys"] == 3
    frames = session.store.events(kind="screen", forward=True)
    assert [f["body"]["key"] for f in frames] == [None, "a", "b", "c"]
    assert [Screen.restore(f["body"]["screen"]).lines[1] for f in frames[1:]] == ["key=a", "key=b", "key=c"]


@pytest.mark.parametrize(
    ("step", "sent"),
    [
        ({"guard": "Missing"}, 0),
        ({"stop_on": ["KEY=B"]}, 2),
        ({"checks": [{"at": 2, "expect": "missing"}]}, 2),
        ({"after": "missing"}, 3),
    ],
)
async def test_guard_aborts_remaining_keys(session: Session, step, sent):
    result = await session.batch(plan(keys=["abc"], **step), lambda: False)
    assert result["interrupted"] and result["sent"] == sent
    assert session.store.stats["keys"] == sent


async def test_operator_interrupt_between_keys(session: Session):
    result = await session.batch(plan(keys=["abc"]), lambda: session.store.stats["keys"] == 1)
    assert "Operator" in result["interrupted"] and result["sent"] == 1


async def test_startup_exit_relaunch_is_bounded_and_drops_pending_keys(session: Session, monkeypatch):
    keys = []

    async def exit_game(key, origin):
        keys.append(key)
        raise GameExited

    async def relaunch():
        session.record(Screen(80, (lcs.TITLE,)), "launch")

    monkeypatch.setattr(session, "press", exit_game)
    monkeypatch.setattr(session, "connect", relaunch)
    session.record(Screen(80, (lcs.FOUNDER, "HISTORY: Let Me Choose", "when ready to begin")), "display")
    for place in ("founder setup", "title"):
        result = await session.batch(plan(keys=["Space", "b"]), lambda: False)
        assert place in result["interrupted"] and lcs.TITLE in result["final"]
    with pytest.raises(GameExited):
        await session.batch(plan(keys=["Esc", "a"]), lambda: False)
    assert keys == ["Space", "Space", "Esc"]
    assert session.store.stats["interruptions"] == 2


@pytest.mark.parametrize("situation", ["ordinary screen", "deleted save", "new save", "paused"])
async def test_no_relaunch_outside_a_fresh_start(session: Session, monkeypatch, situation):
    paused = False

    async def exit_game(key, origin):
        nonlocal paused
        paused = situation == "paused"
        if situation == "new save":
            session.directory.mkdir()
            (session.directory / "trial.dat").write_bytes(b"save")
        raise GameExited

    monkeypatch.setattr(session, "press", exit_game)
    if situation != "ordinary screen":
        session.record(Screen(80, (lcs.TITLE,)), "launch")
    if situation == "deleted save":
        session.store.record("checkpoint", {"files": {}})
    with pytest.raises(GameExited):
        await session.batch(plan(keys=["Space"]), lambda: paused)
    assert session.startup_restarts == 0


def test_agent_cannot_leave_unresolved_save_menu_on_second_resume(session: Session):
    session.record(Screen(80, (lcs.TITLE,)), "launch")
    session.check_resume()
    session.store.record("checkpoint", {"files": {}})
    with pytest.raises(ValueError, match="no longer present"):
        session.check_resume()
    session.record(Screen(80, (lcs.LOAD,)), "reattach")
    session.saves = {"one.dat": (123, 456)}
    for _ in range(2):
        with pytest.raises(ValueError, match="confirm"):
            session.check_resume()
    session.record(Screen(80, ("Game in progress",)), "operator")
    session.check_resume()


def base_screen() -> Screen:
    rows = [""] * 25
    rows[8] = "TAB - Next Squad   Z - Next Location"
    rows[22:24] = ["FREE SPEECH", lcs.BASE]
    return Screen(80, tuple(rows))


@pytest.mark.parametrize("overlay", ["editor", "report", "prompt", "cursor"])
async def test_stop_never_types_into_a_base_overlay(session: Session, monkeypatch, overlay: str):
    assert session.terminal
    rows = list(base_screen().lines)
    rows[13] = lcs.TITLE
    if overlay == "editor":
        rows[16:18] = ["What is your new slogan?", "Draft"]
    elif overlay == "report":
        rows[8] = "A report from today's events"
    elif overlay == "prompt":
        rows[15] = "Continue?"
    frame = Screen(80, tuple(rows), cursor=(0, 17) if overlay in {"cursor", "editor"} else None)
    monkeypatch.setattr(session.terminal, "frame", frame)
    assert not lcs.at_base(frame) and lcs.exit_key(frame) is None
    with pytest.raises(ValueError, match="Return to base"):
        await session.stop()
    assert not session.store.latest("input") and session.screen == frame


@pytest.mark.parametrize("previous", [True, False])
async def test_stop_warns_if_base_exit_did_not_update_a_save(session: Session, monkeypatch, previous: bool):
    assert session.terminal
    base = base_screen()
    if previous:
        session.directory.mkdir()
        (session.directory / "old.dat").write_bytes(b"old")
    monkeypatch.setattr(session.terminal, "frame", base)

    async def close_game(key):
        assert key == "x"
        raise GameExited

    monkeypatch.setattr(session.terminal, "press", close_game)
    with pytest.raises(ValueError, match="updated native save"):
        await session.stop()
    assert session.terminal is None
    await session.exited()
    assert len(session.store.events(kind="exit")) == 1


async def test_parameterized_workflow_with_collection(session: Session):
    procedure = Procedure.model_validate(
        {
            "steps": [
                {"when": "Absent", "keys": ["z"]},
                {"guard": "Roster", "keys": ["{letter}"], "after": "key={letter}"},
                {"capture": {"label": "{letter} {group}", "first": 2, "contains": "key="}},
            ]
        }
    )
    steps = compile_steps(procedure, {"group": "staff"}, [{"letter": "a"}, {"letter": "b"}])
    output = await session.batch(steps, lambda: False, "collect")
    assert output["sent"] == 2
    assert output["captures"] == [
        {"label": "a staff", "count": 1, "lines": ["key=a"]},
        {"label": "b staff", "count": 1, "lines": ["key=b"]},
    ]
    assert session.store.stats["procedures"] == 1


def test_macro_limits_validate_every_row_before_input():
    proc = Procedure(steps=[Step(keys=["{key}"])])
    cases: list[list[Params]] = [[{"key": "a"}, {}], [{"key": "abc"}] * 60, [{"key": "a"}] * 101, []]
    for rows in cases:
        with pytest.raises(ValueError):
            compile_steps(proc, rows=rows)
    with pytest.raises(ValidationError):
        Step.model_validate({"keys": ["x"], "command": "text"})
    with pytest.raises(ValueError):
        plan(keys=["x"], inspect=[2])
    assert plan(keys=["{x.__class__}"])[0].keys == list("{x.__class__}")


async def test_unsettled_interrupts_without_next_key(session: Session):
    result = await execute(
        plan(keys=["a", "b"]), session.screen, lambda key: session.press(key, "agent"), lambda: False, lambda: True
    )
    assert result["sent"] == 1 and "settle" in result["interrupted"]
