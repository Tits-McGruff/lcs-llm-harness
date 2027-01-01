"""Durable delivery of observations. Only completed generations advance the cursor."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from .store import Data, Store, encode


def stamp(event: Data) -> str:
    return f"#{event['id']} {datetime.fromtimestamp(event['at'], UTC):%Y-%m-%d %H:%M UTC}"


def watermark(store: Store) -> Data:
    previous = store.get("delivery")
    if previous is not None:
        return previous
    # Legacy journals have no request cursor. Do not resurrect old instructions.
    last = store.latest("assistant")
    return {"through": last["id"] if last else 0, "pages": {}}


def receipt(event: Data) -> str:
    data = event["body"]
    if event["kind"] == "message":
        return f"One-time message from operator at {stamp(event)}\n{data['text']}"
    output = data["output"]
    detail = {k: v for k, v in output.items() if k != "final"}
    final = "\n" + output["final"] if "final" in output else ""
    return f"Result #{event['id']} {data['name']}\n{encode(detail)}{final}"


def open_mail(store: Store) -> list[tuple[Data, int]]:
    cursor = watermark(store)
    waiting = [(store.event(int(i)), offset) for i, offset in cursor["pages"].items()]
    for kind in ("message", "result"):
        waiting.extend(
            (event, 0)
            for event in store.events(kind=kind, after=cursor["through"], limit=-1)
            if kind == "message" or event["body"].get("tool") or event["body"].get("trigger")
        )
    return sorted(waiting, key=lambda item: item[0]["id"])


def reconcile(store: Store) -> None:
    """A process can die between recording an intent and recording its result."""
    tool = store.latest("tool")
    last = store.latest("result")
    if not tool or (last and last["id"] > tool["id"]):
        return
    data = tool["body"]
    keys = store.events(kind="input", after=tool["id"], forward=True, limit=128)
    frames = store.events(kind="screen", after=tool["id"], forward=True, limit=512)
    store.record(
        "result",
        {
            "tool": tool["id"],
            "name": data["name"],
            "args": data["arguments"],
            "output": {
                "interrupted": "Host interrupted. Outcome uncertain. Do not repeat commands. Check live state.",
                "input_intents": [k["id"] for k in keys],
                "recorded_screens": [e["id"] for e in frames if not e["body"].get("transient")],
            },
        },
    )


def round_messages(
    content: str, calls: list[Data], outputs: list[str], field: str = "", reasoning: str = ""
) -> list[Data]:
    if not calls:
        return [
            {"role": "assistant", "content": content},
            {"role": "user", "content": "Use a tool now to act or take notes."},
        ]
    assistant: Data = {
        "role": "assistant",
        "content": content or None,
        "tool_calls": [
            {"id": c["id"], "type": "function", "function": {"name": c["name"], "arguments": c["arguments"]}}
            for c in calls
        ],
    }
    if field and reasoning:
        assistant[field] = reasoning
    return [
        assistant,
        *[
            {"role": "tool", "tool_call_id": c["id"], "name": c["name"], "content": out}
            for c, out in zip(calls, outputs, strict=True)
        ],
    ]


def replay_round(store: Store, events: list[Data], field: str, model: str) -> list[Data]:
    if not events or any(e["kind"] != "result" or not e["body"].get("tool") for e in events):
        return []
    prior = store.latest("assistant", events[0]["id"])
    if not prior or prior["body"].get("model") != model:
        return []
    body = prior["body"]
    calls = [e["body"].get("call") for e in events]
    if not all(calls) or [c["id"] for c in calls if c] != [c["id"] for c in body["calls"]]:
        return []
    if any(e["body"].get("assistant") != prior["id"] for e in events):
        return []
    return round_messages(
        body["content"], [c for c in calls if c], [receipt(e) for e in events], field, body["reasoning"]
    )


@dataclass
class Delivery:
    through: int
    pages: dict[str, int]

    def state(self) -> Data:
        return {"through": self.through, "pages": self.pages}

    def pack(self, store: Store, field: str, model: str, available: int, *, live: str = "") -> list[Data]:
        """Prefer a whole tool round. Fall back to ordered pages, never implicit truncation."""
        waiting = open_mail(store)
        if not waiting:
            return []
        if not self.pages and not any(offset for _, offset in waiting):
            full = replay_round(store, [e for e, _ in waiting], field, model)
            if full and len(encode(full).encode()) <= available:
                return full
        # A large historical report must not hide the result of the latest action
        # on every subsequent turn. Reserve space for older pages to advance too.
        cursor = watermark(store)["through"]
        fresh = [item for item in waiting if item[0]["id"] > cursor]
        older = [item for item in waiting if item[0]["id"] <= cursor]
        lines = []
        reserve = min(available // 3, 800) if older and fresh and available >= 300 else 0
        for event, offset in [*reversed(fresh), *older]:
            ident = str(event["id"])
            body = event["body"]
            content = receipt(event)
            final = (body.get("output") or {}).get("final")
            full = len(content)
            if final and live.endswith(final) and content.endswith("\n" + final):
                content = content[: -len(final) - 1]
                if offset >= len(content):
                    continue
            heading = f"#{ident} {body.get('name', event['kind'])} offset {offset}/{full}\n"
            room = available - (reserve if event["id"] > cursor else 0) - len(heading.encode()) - 24
            if room < 8:
                self.pages[ident] = offset
                continue
            if room > 350 and event["kind"] == "result" and not offset:
                attempt = f"Already attempted {body.get('args', '')[:60]}\n"
                heading += attempt
                room -= len(attempt.encode())
            segment = content[offset:].encode()[:room].decode(errors="ignore")
            lines.append(heading + segment)
            available -= len(lines[-1].encode()) + 2
            if offset + len(segment) < len(content):
                self.pages[ident] = offset + len(segment)
        if self.pages:
            lines.append("More evidence queued. Do not repeat actions.")
        return [{"role": "user", "content": "\n\n".join(lines)}]
