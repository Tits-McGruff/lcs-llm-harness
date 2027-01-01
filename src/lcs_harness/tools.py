"""A compact, portable function-calling vocabulary for local models."""

from typing import Any, Literal

from pydantic import Field

from .config import Strict
from .memory import Memory, valid_name
from .procedures import Params, Procedure, Step
from .program import Script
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
        "Use text:Enter to type the word Enter. guard must be visible NOW. after must be visible at the end. "
        "inspect lists 1-based key positions to also show. checks require text at those positions. "
        "stop_on aborts on any listed text. Text matches ignore case. "
        "Set save_as to a new name to keep this batch as a procedure if it completes.",
        {**PLAY, "save_as": STRING},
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
        "procedure",
        'Repeat a saved route with {"action":"run","name":"visit"}. save writes or replaces named steps. '
        "guard checks text BEFORE that step. after checks text AFTER it. Use literal screen text. "
        "run executes once per row, default once. "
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
        "script",
        "Sandboxed Python programs. help gives API. test accepts code or name and optional screen ID at (replay only). "
        "save stores code. run executes saved name with args dict. Last expression returns report. "
        "screen() returns text. play(keys,guard) returns text. get(key,default) and put(key,value) use separate JSON records. "
        "run(name,args) calls another program. arm fires on new screens containing when, up to times.",
        {
            "action": {
                "type": "string",
                "enum": ["help", "list", "read", "save", "delete", "test", "run", "arm", "disarm"],
            },
            "name": STRING,
            "code": STRING,
            "args": {"type": "object"},
            "description": STRING,
            "at": INTEGER,
            "when": STRING,
            "times": INTEGER,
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


class PlayRequest(Step):
    save_as: str | None = None

    def prepare(self, store: Store) -> Procedure:
        if self.save_as is not None:
            name = valid_name(self.save_as)
            if store.item("procedure", name) is not None:
                raise ValueError(f"Procedure {name!r} already exists. Use procedure run to repeat or save to edit it.")
        step = Step.model_validate(self.model_dump(exclude={"save_as"}))
        return Procedure(
            literal=any("{" in key for key in step.keys)
            or any(
                "{" in text
                for text in [step.guard or "", step.after or "", *step.stop_on, *(c.expect for c in step.checks)]
            ),
            steps=[step],
        )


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


def validate(name: str, args: Any) -> PlayRequest | Memory | ProcedureRequest | Observation | Handoff | Script:
    if name == "script":
        return Script.model_validate(args)
    if name == "play":
        return PlayRequest.model_validate(args)
    if name == "memory":
        return Memory.model_validate(args)
    if name == "procedure":
        return ProcedureRequest.model_validate(args)
    if name == "observe":
        return Observation.model_validate(args)
    if name == "compact":
        return Handoff.model_validate(args)
    raise ValueError(f"Unknown tool {name}")
