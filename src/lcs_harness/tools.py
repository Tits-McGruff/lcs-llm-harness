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

TOOLS = [
    tool(
        "play",
        "Press up to 128 keys, returning only the final screen by default. Each string is literal text "
        "or one of Enter Space Esc Tab Backspace Up Down Left Right Home End PageUp PageDown Delete Insert F1-F12. "
        "Use text:Enter to type the word Enter. guard must appear before, after must appear at end. "
        "inspect lists individual key positions (1-based) to also return. checks require text at those positions. "
        "stop_on interrupts on any listed text. Matches ignore case.",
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
        "history searches prior events. read uses character offset. write overwrites, append adds text, replace "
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
        },
        ["action"],
    ),
    tool(
        "procedure",
        "Save or overwrite a reusable list of play steps. Each step accepts play fields and optional "
        "when (skip unless text present), capture {label,first,last,contains} to collect matching rows and counts. "
        "A capture-only step needs no keys. {param} in any string uses args or the current row. run repeats the "
        'steps for each supplied rows object (otherwise once). Example steps: [{"keys":["{letter}"],'
        '"guard":"Roster"},{"capture":{"first":2,"last":8}}]. Run with rows [{"letter":"a"}].',
        {
            "action": {"type": "string", "enum": ["list", "read", "save", "delete", "run"]},
            "name": STRING,
            "description": STRING,
            "steps": {"type": "array", "items": {"type": "object"}},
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
    action: Literal["list", "read", "save", "delete", "run"]
    name: str = ""
    description: str = ""
    steps: list[Step] = Field(default_factory=list)
    args: Params = Field(default_factory=dict)
    rows: list[Params] | None = None

    def resolve(self, store: Store) -> Data | Procedure:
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
