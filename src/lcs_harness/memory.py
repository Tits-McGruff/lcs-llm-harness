"""Editable, versioned text memory, independent of the current model window."""

import re
from typing import Literal

from pydantic import Field

from .config import Strict
from .store import Data, Store, encode

SCRATCH = "scratchpad"


def valid_name(name: str) -> str:
    if not isinstance(name, str) or not 1 <= len(name) <= 96 or not name.isprintable() or name != name.strip():
        raise ValueError("Use a printable name of 1 to 96 characters without outer whitespace")
    return name


def add_document(store: Store, name: str, content: str) -> None:
    # Stable sections are addressable even after a reset. No file paths are exposed to tools.
    for i, start in enumerate(range(0, len(content), 6000), 1):
        store.put("document", f"docs/{name}/{i:03}", content[start : start + 6000], "operator")


class Memory(Strict):
    action: Literal["list", "read", "search", "history", "write", "append", "replace", "delete", "receipt"]
    name: str = SCRATCH
    text: str = ""
    query: str = ""
    kind: str = Field(default="", max_length=32)
    offset: int = Field(default=0, ge=0, le=10_000_000)

    at: int = Field(default=0, ge=0, le=2**63 - 1)

    def run(self, store: Store) -> Data:
        name = valid_name(self.name)
        kind = "document" if name.startswith("docs/") else "note"
        if self.action == "receipt":
            event = store.event(self.at)
            if event["kind"] != "result":
                raise ValueError("Supply a tool result event ID in at")
            text = encode(event["body"]["output"])
            return {"at": self.at, "length": len(text), "text": text[self.offset : self.offset + 6000]}
        if self.action == "list":
            matches = [
                item
                for item in store.items(values=False)
                if item["kind"] in {"note", "document", "file"}
                and item["name"].casefold().startswith(self.query.casefold())
            ]
            return {"count": len(matches), "items": matches[self.offset : self.offset + 40]}
        if self.action in ("history", "search") and not self.query.strip():
            raise ValueError("Supply a query")
        if self.action == "history":
            hits = store.events(query=self.query, kind=self.kind, before=self.offset or None, limit=12)
            snippets = []
            for event in hits:
                body = event["body"]
                if event["kind"] == "screen":
                    text = "\n".join(body["screen"]["lines"])
                elif event["kind"] == "assistant":
                    text = body["content"] + " " + encode(body["calls"])
                elif event["kind"] not in {
                    "message",
                    "tool",
                    "result",
                    "note",
                    "document",
                    "file",
                    "partial",
                    "execution",
                    "input",
                    "compaction",
                }:
                    continue
                elif event["kind"] == "partial":
                    text = body.get("content", "") + " " + body.get("call", "")
                else:
                    text = encode(body)
                index = max(0, text.casefold().find(self.query.casefold()))
                snippets.append(
                    {"id": event["id"], "kind": event["kind"], "excerpt": text[max(0, index - 120) : index + 220]}
                )
            return {"matches": snippets, "older_than": hits[-1]["id"] if hits else None}
        if self.action == "search":
            matches = []
            for item in store.items():
                if item["kind"] not in {"note", "document"}:
                    continue
                text = item["value"] if isinstance(item["value"], str) else encode(item["value"])
                found = re.search(re.escape(self.query), text, re.IGNORECASE)
                if found or self.query.casefold() in item["name"].casefold():
                    pos = found.start() if found else 0
                    matches.append(
                        {
                            "name": item["name"],
                            "kind": item["kind"],
                            "source": item["source"],
                            "offset": max(0, pos - 120),
                            "excerpt": text[max(0, pos - 120) : pos + 250],
                        }
                    )
            return {"count": len(matches), "matches": matches[self.offset : self.offset + 12]}
        old = store.item(kind, name)
        if self.action == "read":
            if old is None:
                raise ValueError(f"No text named {name}. Use list to find it.")
            revision = store.revision(kind, name)
            assert revision
            return {
                "name": name,
                "source": revision["body"]["source"],
                "length": len(old),
                "text": old[self.offset : self.offset + 6000],
            }
        if kind == "document":
            raise ValueError("Reference documents are read-only")
        value: str | None = self.text
        if self.action == "append":
            value = (old or "") + self.text
        elif self.action == "replace":
            if not self.query or old is None or old.count(self.query) != 1:
                raise ValueError(
                    "Use write to replace a whole note. For replace, supply a query matching exactly once."
                )
            value = old.replace(self.query, self.text, 1)
        elif self.action == "delete":
            if old is None:
                raise ValueError("No such note")
            value = None
        if value and len(value) > 64000:
            raise ValueError("Use multiple notes for more than 64000 characters")
        revision = store.put("note", name, value)
        return {"name": name, "revision": revision, "length": len(value or "")}
