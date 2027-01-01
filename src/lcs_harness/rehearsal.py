"""Rehearse a procedure against an immutable prefix of the recorded terminal history."""

from .procedures import Instruction, execute
from .screen import Screen
from .store import Data, Store


async def rehearse(store: Store, at: int, plan: list[Instruction]) -> Data:
    """Only match keys actually observed. Never predict a screen for a different action."""
    first = store.latest("screen", at)
    if first is None or first["id"] != at:
        raise ValueError("Use a recorded screen ID from play's start_screen or memory history with kind=screen")
    frame = Screen.restore(first["body"]["screen"])
    trace = iter(store.terminal_trace(at, 2 * sum(len(step.keys) for step in plan)))
    last = at

    async def match(key: str) -> Screen:
        nonlocal last
        intent = next(trace, None)
        if not intent or intent["kind"] != "input" or intent["body"]["origin"] not in {"agent", "operator"}:
            raise ValueError(f"No uninterrupted recorded input after screen #{last}")
        body = intent["body"]
        if key != body["key"]:
            raise ValueError(f"After screen #{last}, proposed {key!r} but the recording used {body['key']!r}")
        observed = next(trace, None)
        if (
            not observed
            or observed["kind"] != "screen"
            or any(observed["body"].get(k) != body.get(k) for k in ("key", "origin", "batch"))
        ):
            raise ValueError(f"No matching observation for input #{intent['id']}")
        last = observed["id"]
        return Screen.restore(observed["body"]["screen"])

    outcome = await execute(plan, frame, match, lambda: False, lambda: False)
    outcome["matched_keys"] = outcome.pop("sent")
    outcome["historical_screen"] = outcome.pop("final")
    return {"rehearsal": True, "sent": 0, "start_screen": at, "end_screen": last, **outcome}
