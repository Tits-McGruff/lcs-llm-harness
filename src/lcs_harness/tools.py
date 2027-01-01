"""A compact, portable function-calling vocabulary for local models."""

from typing import Any

from pydantic import Field

from .batch import PlayRequest
from .config import Strict
from .memory import Memory
from .store import Data
from .workspace import Shell, Trigger


def tool(name: str, description: str, params: Data, required: list[str]) -> Data:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {"type": "object", "properties": params, "required": required, "additionalProperties": False},
        },
    }


STRING = {"type": "string"}
INTEGER = {"type": "integer"}
STRINGS = {"type": "array", "items": STRING}
PLAY = {
    "keys": {**STRINGS, "maxItems": 128},
    "guard": STRING,
    "after": STRING,
    "stop_on": {**STRINGS, "maxItems": 12},
    "inspect": {"type": "array", "items": INTEGER, "maxItems": 12},
    "checks": {
        "type": "array",
        "maxItems": 20,
        "items": {"type": "object", "properties": {"at": INTEGER, "expect": STRING}, "required": ["at", "expect"]},
    },
}
TOOLS = [
    tool(
        "play",
        "Press up to 128 keys, returning only the final screen by default. Each string is literal text "
        "or one of Enter Space Esc Tab Backspace Up Down Left Right Home End PageUp PageDown Delete Insert F1-F12. "
        "Use text:Enter to type the word Enter. guard must be visible NOW. after must be visible at the end. "
        "inspect lists 1-based key positions to also show. checks require text at those positions. "
        "stop_on aborts on any listed text. Text matches ignore case.",
        PLAY,
        ["keys"],
    ),
    tool(
        "observe",
        "Read current terminal or a prior screen event ID at. Optional first/last rows are 1-based.",
        {"first": INTEGER, "last": INTEGER, "at": INTEGER},
        [],
    ),
    tool(
        "memory",
        "Persistent text. Default scratchpad and normal notes are campaign-specific. Use knowledge/ names for transferable lessons. list accepts prefix query. search finds notes/docs. receipt reads result at event ID with offset. "
        "history searches prior events (kind=screen for screen IDs). read uses character offset. write overwrites, append adds text, replace "
        "changes a unique exact query to text. delete removes a note. docs/ is read-only.",
        {
            "action": {
                "type": "string",
                "enum": ["list", "read", "search", "history", "write", "append", "replace", "delete", "receipt"],
            },
            "name": STRING,
            "text": STRING,
            "query": STRING,
            "offset": INTEGER,
            "at": INTEGER,
            "kind": STRING,
        },
        ["action"],
    ),
    tool(
        "shell",
        "Run Bash in persistent /workspace with offline CPython. Use cat > file.py <<'PY' then newline, code, newline, PY on its own line. Run python file.py. "
        "from lcs import screen, play, grid, history, memory. screen() returns text, play(['r','Enter'], guard='visible text') returns new text. "
        "help via python -c 'import lcs; help(lcs)'. Only software/ transfers to other campaigns. Keep world data outside software/.",
        {"command": STRING},
        ["command"],
    ),
    tool(
        "trigger",
        "set a named shell command to run on a changed screen containing when after a turn, up to times. list or remove by name.",
        {
            "action": {"type": "string", "enum": ["set", "list", "remove"]},
            "name": STRING,
            "command": STRING,
            "when": STRING,
            "times": INTEGER,
        },
        ["action"],
    ),
    tool(
        "compact",
        "Start a fresh context now. Give a concise handoff with verified progress, assumptions, unresolved "
        "risks and next moves. External notes and files persist.",
        {"summary": STRING},
        ["summary"],
    ),
]


class Observation(Strict):
    at: int | None = Field(None, ge=1, le=2**63 - 1)
    first: int = 1
    last: int | None = None


class Handoff(Strict):
    summary: str = Field(min_length=1, max_length=4000)


def validate(name: str, args: Any) -> PlayRequest | Memory | Shell | Trigger | Observation | Handoff:
    if name == "shell":
        return Shell.model_validate(args)
    if name == "trigger":
        return Trigger.model_validate(args)
    if name == "play":
        return PlayRequest.model_validate(args)
    if name == "memory":
        return Memory.model_validate(args)
    if name == "observe":
        return Observation.model_validate(args)
    if name == "compact":
        return Handoff.model_validate(args)
    raise ValueError(f"Unknown tool {name}")
