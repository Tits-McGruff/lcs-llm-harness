"""Rehearse against an immutable prefix of the recorded terminal history."""

from .procedures import MAX_KEYS, Instruction, execute
from .screen import Screen
from .store import Data, Store


class Recording:
    """Sequential replay. Divergence ends the run without guessing a new screen."""

    def __init__(self, store: Store, at: int):
        first = store.latest("screen", at)
        if not first or first["id"] != at or first["body"].get("transient"):
            raise ValueError("Use a recorded screen ID from play's start_screen or memory history with kind=screen")
        self.frame = Screen.restore(first["body"]["screen"])
        self.trace = iter(store.terminal_trace(at, MAX_KEYS * 2))
        self.last = at

    async def match(self, key: str) -> Screen:
        intent = next(self.trace, None)
        if not intent or intent["kind"] != "input" or intent["body"]["origin"] not in {"agent", "operator"}:
            raise ValueError(f"No uninterrupted recorded input after screen #{self.last}")
        body = intent["body"]
        if key != body["key"]:
            raise ValueError(f"After screen #{self.last}, proposed {key!r} but the recording used {body['key']!r}")
        observed = next(self.trace, None)
        if (
            not observed
            or observed["kind"] != "screen"
            or any(observed["body"].get(k) != body.get(k) for k in ("key", "origin", "batch"))
        ):
            raise ValueError(f"No matching observation for input #{intent['id']}")
        self.last = observed["id"]
        self.frame = Screen.restore(observed["body"]["screen"])
        return self.frame


async def rehearse(store: Store, at: int, plan: list[Instruction]) -> Data:
    recording = Recording(store, at)
    outcome = await execute(plan, recording.frame, recording.match, lambda: False, lambda: False)
    outcome["matched_keys"] = outcome.pop("sent")
    outcome["historical_screen"] = outcome.pop("final")
    return {"rehearsal": True, "sent": 0, "start_screen": at, "end_screen": recording.last, **outcome}
