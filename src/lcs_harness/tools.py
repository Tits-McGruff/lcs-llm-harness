"""A compact, portable function-calling vocabulary for local models."""

from typing import Any, Literal

from pydantic import Field

from .config import Strict
from .memory import Memory, valid_name
from .procedures import Params, Procedure, Step
from .store import Data, Store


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
STEP = {
    "type": "object",
    "properties": {
        **PLAY,
        "when": STRING,
        "capture": {
            "type": "object",
            "properties": {
                "label": STRING,
                "first": INTEGER,
                "last": INTEGER,
                "contains": STRING,
                "columns": {
                    "type": "object",
                    "additionalProperties": {"type": "array", "items": INTEGER, "minItems": 2, "maxItems": 2},
                },
                "group_by": STRING,
                "summary_only": {"type": "boolean"},
            },
        },
    },
}

TOOLS = [
    tool(
        "play",
        "Press up to 128 keys, returning only the final screen by default. Each string is literal text "
        "or one of Enter Space Esc Tab Backspace Up Down Left Right Home End PageUp PageDown Delete Insert F1-F12. "
        "Use text:Enter to type the word Enter. guard must appear before, after must appear at end. "
        "inspect lists individual key positions (1-based) to also return. checks require text at those positions. "
        "stop_on aborts on any listed text. Use checks or after for expected success. Matches ignore case.",
        PLAY,
        ["keys"],
    ),
    tool(
        "observe",
        "Read current terminal without input. Optional first/last rows are 1-based.",
        {"first": INTEGER, "last": INTEGER},
        [],
    ),
    tool(
        "memory",
        "Persistent text. Default name scratchpad. list accepts prefix query. search finds notes/docs. "
        "history searches prior events (kind=screen for screen IDs). read uses character offset. write overwrites, append adds text, replace "
        "changes a unique exact query to text. delete removes a note. docs/ is read-only.",
        {
            "action": {
                "type": "string",
                "enum": ["list", "read", "search", "history", "write", "append", "replace", "delete"],
            },
            "name": STRING,
            "text": STRING,
            "query": STRING,
            "offset": INTEGER,
            "kind": STRING,
        },
        ["action"],
    ),
    tool(
        "procedure",
        "Save or overwrite named reusable play steps. run executes by name once per supplied row, default once. "
        'Use {letter} in strings with args {"letter":"a"} or rows [{"letter":"a"},{"letter":"b"}]. '
        "when skips a step unless text appears. capture collects nonblank rows after optional keys. "
        'Optional columns {"status":[21,30]} use 1-based inclusive bounds. group_by counts by column. '
        "test rehearses saved or draft steps against recorded keys starting at screen ID at (e.g. start_screen), "
        "without live input. Only run sends keys.",
        {
            "action": {"type": "string", "enum": ["list", "read", "save", "delete", "test", "run"]},
            "name": STRING,
            "description": STRING,
            "steps": {"type": "array", "items": STEP, "maxItems": 32},
            "at": INTEGER,
            "args": {"type": "object"},
            "rows": {"type": "array", "items": {"type": "object"}},
        },
        ["action"],
    ),
    tool(
        "compact",
        "Start a fresh context now. Give a concise handoff with verified progress, assumptions, unresolved "
        "risks and next moves. External notes and procedures persist.",
        {"summary": STRING},
        ["summary"],
    ),
]


class ProcedureRequest(Strict):
    action: Literal["list", "read", "save", "delete", "test", "run"]
    name: str = ""
    description: str = ""
    steps: list[Step] = Field(default_factory=list)
    args: Params = Field(default_factory=dict)
    rows: list[Params] | None = None
    at: int | None = Field(default=None, ge=1, le=2**63 - 1)

    def resolve(self, store: Store) -> Data | Procedure:
        if self.action == "test":
            if self.at is None:
                raise ValueError("test requires a recorded screen ID in at")
            if self.steps:
                return Procedure(description=self.description, steps=self.steps)
        elif self.at is not None:
            raise ValueError("Only test accepts a historical screen ID")
        if self.action == "run" and self.steps:
            raise ValueError("Use save to change steps. Run only accepts a saved procedure name and parameters.")
        if self.action == "list":
            return {"procedures": [i["name"] for i in store.items(values=False) if i["kind"] == "procedure"]}
        name = valid_name(self.name)
        if self.action == "save":
            proc = Procedure(description=self.description, steps=self.steps)
            saved = proc.model_dump(exclude_defaults=True)
            return {"name": name, "revision": store.put("procedure", name, saved)}
        value = store.item("procedure", name)
        if value is None:
            raise ValueError(f"No procedure named {name}")
        if self.action == "read":
            return value
        if self.action == "delete":
            return {"deleted": name, "revision": store.put("procedure", name, None)}
        return Procedure.model_validate(value)


class Observation(Strict):
    first: int = 1
    last: int | None = None


class Handoff(Strict):
    summary: str = Field(min_length=1, max_length=4000)


def validate(name: str, args: Any) -> Step | Memory | ProcedureRequest | Observation | Handoff:
    if name == "play":
        return Step.model_validate(args)
    if name == "memory":
        return Memory.model_validate(args)
    if name == "procedure":
        return ProcedureRequest.model_validate(args)
    if name == "observe":
        return Observation.model_validate(args)
    if name == "compact":
        return Handoff.model_validate(args)
    raise ValueError(f"Unknown tool {name}")
