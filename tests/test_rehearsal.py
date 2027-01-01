"""Only observed actions can advance a recorded rehearsal. No live game required."""

import pytest
from pydantic import ValidationError

from lcs_harness.agent import Agent
from lcs_harness.config import Profile
from lcs_harness.procedures import Capture, Procedure, compile_steps
from lcs_harness.rehearsal import rehearse
from lcs_harness.screen import Screen
from lcs_harness.session import Session

PROFILE = Profile(base_url="http://localhost:8080/v1", model="test")


async def test_procedure_rehearsal_reuses_live_interpreter_without_input(session: Session):
    agent = Agent(session, PROFILE)
    first = await agent.dispatch("play", {"keys": ["a", "b"]})
    assert first["start_screen"] < first["end_screen"]
    await agent.dispatch("play", {"keys": ["c"]})
    steps = [{"keys": ["{key}"], "after": "key={key}", "capture": {"label": "{key}", "first": 2, "last": 2}}]
    await agent.dispatch("procedure", {"action": "save", "name": "visit", "steps": steps})
    before = session.store.last_id
    result = await agent.dispatch(
        "procedure",
        {"action": "test", "name": "visit", "at": first["start_screen"], "rows": [{"key": "a"}, {"key": "b"}]},
    )
    assert session.store.last_id == before
    assert result["rehearsal"] and result["sent"] == 0 and result["matched_keys"] == 2
    assert result["end_screen"] == first["end_screen"]
    assert "key=b" in result["historical_screen"] and "key=c" in result["final"]
    assert result["captures"][0]["lines"] == ["key=a"]
    assert session.store.stats["keys"] == 3 and not session.store.stats["procedures"]
    hits = await agent.dispatch("memory", {"action": "history", "kind": "screen", "query": "Ada"})
    assert hits["matches"][0]["id"] == first["start_screen"]
    with pytest.raises(ValueError, match="Only test"):
        await agent.dispatch("procedure", {"action": "run", "name": "visit", "at": first["start_screen"]})
    assert session.store.stats["keys"] == 3


async def test_failed_rehearsal_skips_other_live_calls_in_same_response(session: Session):
    agent = Agent(session, PROFILE)
    start = session.frame_id
    await session.press("a", "operator")
    response = {
        "content": "",
        "finish": "tool_calls",
        "calls": [
            {
                "name": "procedure",
                "id": "first",
                "arguments": '{"action":"test","at":' + str(start) + ',"steps":[{"keys":["b"]}]}',
            },
            {"name": "play", "id": "second", "arguments": '{"keys":["z"]}'},
        ],
    }
    await agent.act(response)
    assert session.store.stats["keys"] == 0 and session.store.stats["procedure_tests"] == 1
    assert "skipped" in (session.store.latest("result") or {})["body"]["output"]


async def test_rehearsal_reports_divergence_and_leaves_drafts_unsaved(session: Session):
    agent = Agent(session, PROFILE)
    start = session.frame_id
    await agent.dispatch("play", {"keys": ["ab"]})
    result = await agent.dispatch("procedure", {"action": "test", "at": start, "steps": [{"keys": ["ac"]}]})
    assert result["matched_keys"] == 1 and "recording used 'b'" in result["interrupted"]
    assert not session.store.items()
    draft = compile_steps(Procedure.model_validate({"steps": [{"keys": ["a"]}]}))
    latest = session.store.latest("input")
    assert latest is not None
    for wrong in [latest["id"], 999999]:
        with pytest.raises(ValueError, match="recorded screen"):
            await rehearse(session.store, wrong, draft)


@pytest.mark.parametrize("boundary", ["exit", "process", "screen", "input", "unobserved", "interruption"])
async def test_rehearsal_does_not_jump_across_gaps(session: Session, boundary: str):
    start = session.frame_id
    if boundary == "screen":
        session.record(session.screen, "display")
    elif boundary in ("input", "unobserved"):
        session.store.record("input", {"key": "a", "origin": "agent"})
    else:
        session.store.record(boundary, {})
    if boundary != "unobserved":
        await session.press("a", "agent")
    draft = compile_steps(Procedure.model_validate({"steps": [{"keys": ["a"]}]}))
    result = await rehearse(session.store, start, draft)
    assert result["matched_keys"] == 0 and result["interrupted"]


def test_columns_and_summaries_preserve_fixed_width_fields():
    frame = Screen(24, ("Roster", "A Ada   Rest", "B Bob   Work", "", "C Kay   Rest", "Exit"))
    fields = {"name": (3, 7), "task": (9, 14)}
    full = Capture(first=2, last=5, columns=fields, group_by="task").read(frame)
    assert full["count"] == 3 and full["rows"][0] == {"name": "Ada", "task": "Rest"}
    assert full["counts"] == {"Rest": 2, "Work": 1}
    summary = Capture(first=2, last=5, columns=fields, group_by="task", contains="rest", summary_only=True)
    assert summary.read(frame) == {"label": "screen", "count": 2, "counts": {"Rest": 2}}
    with pytest.raises(ValidationError):
        Capture(columns=fields, group_by="other")
    with pytest.raises(ValidationError):
        Capture(columns={"age": (7, 4)})


async def test_invalid_late_capture_rejected_before_input(session: Session):
    steps = [{"keys": ["ab"]}, {"capture": {"columns": {"skill": [10, 32]}}}]
    result = await session.batch(compile_steps(Procedure.model_validate({"steps": steps})), lambda: False)
    assert "outside" in result["interrupted"]
    assert not session.store.latest("input")
