"""One SQLite journal per campaign. Events and their projections commit together."""

from __future__ import annotations

import json
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from typing import Any

from .config import Experiment

type Data = dict[str, Any]

SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA synchronous=FULL;
CREATE TABLE IF NOT EXISTS events(
 id INTEGER PRIMARY KEY, at REAL NOT NULL, kind TEXT NOT NULL, body TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS kinds ON events(kind,id);
CREATE VIRTUAL TABLE IF NOT EXISTS search USING fts5(words,tokenize='unicode61');
CREATE TABLE IF NOT EXISTS state(name TEXT PRIMARY KEY, body TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS revisions(
 kind TEXT NOT NULL, name TEXT NOT NULL, event INTEGER PRIMARY KEY REFERENCES events,
 deleted INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS items ON revisions(kind,name,event);
"""


def encode(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def search_text(value: Any) -> str:
    if isinstance(value, dict):
        return "\n".join(search_text(item) for item in value.values())
    if isinstance(value, (list, tuple)):
        return "\n".join(search_text(item) for item in value)
    return "" if value is None else str(value)


def unpack(row: sqlite3.Row) -> Data:
    return {"id": row["id"], "at": row["at"], "kind": row["kind"], "body": json.loads(row["body"])}


def catalog(path: Path) -> Data:
    """Read the list entry without opening an active session or migrating anything."""
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        state = {
            key: json.loads(value)
            for key, value in db.execute(
                "SELECT name,body FROM state WHERE name IN ('stats','status','reason','updated','config','mode','progress')"
            )
        }
        if "stats" in state:
            state["stats"] = empty_stats() | state["stats"]
        return state


def empty_stats() -> Data:
    return dict(
        turns=0,
        tools=0,
        batches=0,
        keys=0,
        manual_keys=0,
        prompt=0,
        completion=0,
        cached=0,
        generation_seconds=0.0,
        resets=0,
        retries=0,
        runtime=0.0,
        estimated=0,
        last_prompt=0,
        last_completion=0,
        last_speed=0.0,
        commands=0,
        command_errors=0,
        command_keys=0,
        file_writes=0,
        peak_bytes=0,
        interruptions=0,
    )


def accumulate(stats: Data, kind: str, data: Data) -> None:
    if kind == "assistant":
        usage = data["usage"]
        stats["turns"] += 1
        for name in ("prompt", "completion", "cached", "generation_seconds"):
            stats[name] += usage[name]
        stats["estimated"] += int(usage["estimated"])
        stats["last_prompt"] = usage["prompt"]
        stats["last_completion"] = usage["completion"]
        stats["last_speed"] = round(usage["completion"] / max(0.001, usage["generation_seconds"]), 2)
    elif kind == "tool":
        stats["tools"] += 1
    elif kind == "batch":
        stats["batches"] += 1
    elif kind == "file" and data.get("source") == "agent" and data.get("value") is not None:
        stats["file_writes"] += 1
    elif kind == "execution":
        stats["commands"] += 1
        stats["command_keys"] += data.get("sent", 0)
        stats["command_errors"] += int(data.get("exit_code") != 0 or bool(data.get("interrupted")))
        stats["peak_bytes"] = max(stats["peak_bytes"], data.get("peak_bytes") or 0)
    elif kind == "input":
        if data["origin"] == "agent":
            stats["keys"] += 1
        elif data["origin"] == "operator":
            stats["manual_keys"] += 1
    elif kind == "compaction":
        stats["resets"] += 1
        stats["last_prompt"] = stats["last_completion"] = 0
    elif kind == "retry":
        stats["retries"] += 1
    elif kind == "interruption":
        stats["interruptions"] += 1
    elif kind == "runtime":
        stats["runtime"] += data["seconds"]


class Store:
    def __init__(self, directory: Path):
        self.directory = directory
        self.db = sqlite3.connect(directory / "history.sqlite3")
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        if self.db.execute("PRAGMA user_version").fetchone()[0] == 0:
            # The first pilot journals indexed escaped JSON instead of the text fields.
            with self.db:
                for event in self.db.execute("SELECT id,body FROM events WHERE kind!='screen'"):
                    self.db.execute(
                        "UPDATE search SET words=? WHERE rowid=?", (search_text(json.loads(event["body"])), event["id"])
                    )
                self.db.execute("PRAGMA user_version=1")
        self.stats = empty_stats() | self.get("stats", {})
        self.last_id = self.db.execute("SELECT coalesce(max(id),0) FROM events").fetchone()[0]

    def get(self, key: str, default: Any = None) -> Any:
        row = self.db.execute("SELECT body FROM state WHERE name=?", (key,)).fetchone()
        return json.loads(row[0]) if row else default

    @property
    def config(self) -> Experiment:
        return Experiment.model_validate(self.get("config"))

    def record(self, kind: str, data: Data, *, state: Data | None = None) -> int:
        at = time.time()
        body = encode(data)
        words = "\n".join(data["screen"]["lines"]) if kind == "screen" else search_text(data)
        if kind == "request":
            # Replay retains exact message deltas. Avoid duplicating every prior thought in FTS.
            words = data["sha256"]
        stats = self.stats.copy()
        accumulate(stats, kind, data)
        update = {"updated": at, **(state or {})}
        if stats != self.stats:
            update["stats"] = stats
        with self.db:
            cursor = self.db.execute("INSERT INTO events(at,kind,body) VALUES(?,?,?)", (at, kind, body))
            seq = cursor.lastrowid
            assert seq is not None
            self.db.execute("INSERT INTO search(rowid,words) VALUES(?,?)", (seq, words))
            if kind in ("note", "document", "file", "record"):
                self.db.execute(
                    "INSERT INTO revisions VALUES(?,?,?,?)", (kind, data["name"], seq, data["value"] is None)
                )
            self.db.executemany(
                "INSERT OR REPLACE INTO state VALUES(?,?)", ((key, encode(val)) for key, val in update.items())
            )
        self.last_id = seq
        self.stats = stats
        return seq

    def latest(self, kind: str, at: int | None = None) -> Data | None:
        row = self.db.execute(
            "SELECT * FROM events WHERE kind=? AND id<=? ORDER BY id DESC LIMIT 1",
            (kind, at if at is not None else self.last_id),
        ).fetchone()
        return unpack(row) if row else None

    def event(self, seq: int) -> Data:
        row = self.db.execute("SELECT * FROM events WHERE id=?", (seq,)).fetchone()
        if not row:
            raise ValueError(f"No event #{seq}")
        return unpack(row)

    def events(
        self,
        *,
        query: str = "",
        kind: str | tuple[str, ...] = "",
        before: int | None = None,
        after: int = 0,
        limit: int = 50,
        forward: bool = False,
        activity: bool = False,
    ) -> list[Data]:
        sql = "SELECT e.* FROM events e "
        args: list[Any] = []
        if query.strip() and all(c.isalnum() or c.isspace() for c in query):
            sql += "JOIN search s ON s.rowid=e.id WHERE search MATCH ? AND "
            args.append('"' + query.replace('"', '""') + '"')
        elif query.strip():
            sql += "JOIN search s ON s.rowid=e.id WHERE instr(lower(s.words),lower(?))>0 AND "
            args.append(query)
        else:
            sql += "WHERE "
        sql += "e.id>? AND e.id<? "
        args.extend([after, before if before is not None else self.last_id + 1])
        if isinstance(kind, tuple):
            sql += "AND e.kind IN (" + ",".join("?" for _ in kind) + ") "
            args.extend(kind)
        elif kind:
            sql += "AND e.kind=? "
            args.append(kind)
        if activity:
            sql += "AND e.kind NOT IN ('input','screen','batch','window','runtime','created','process','document','request','manifest','progress','backend','command') "
        sql += ("ORDER BY e.id ASC " if forward else "ORDER BY e.id DESC ") + "LIMIT ?"
        return [unpack(row) for row in self.db.execute(sql, [*args, limit])]

    def revision(self, kind: str, name: str, at: int | None = None) -> Data | None:
        row = self.db.execute(
            """
            SELECT e.* FROM revisions r JOIN events e ON r.event=e.id
            WHERE r.kind=? AND r.name=? AND r.event<=? ORDER BY r.event DESC LIMIT 1""",
            (kind, name, self.last_id if at is None else at),
        ).fetchone()
        return unpack(row) if row else None

    def item(self, kind: str, name: str, at: int | None = None) -> Any:
        revision = self.revision(kind, name, at)
        return revision["body"]["value"] if revision else None

    def items(self, at: int | None = None, *, values: bool = True, file_contents: bool = True) -> list[Data]:
        # The historical projection uses the last revision *at the playhead*, including deletions.
        select = "e.body" if values else "NULL"
        if values and not file_contents:
            select = "json_remove(e.body,'$.value.text','$.value.base64')"
        rows = self.db.execute(
            f"""
            WITH last AS (SELECT max(event) AS seq FROM revisions WHERE event<=? GROUP BY kind,name)
            SELECT r.kind,r.name,r.event,{select} AS body,json_extract(e.body,'$.source') AS source FROM last
            JOIN revisions r ON r.event=last.seq JOIN events e ON e.id=r.event
            WHERE NOT r.deleted ORDER BY r.kind,r.name""",
            (self.last_id if at is None else at,),
        )
        return [
            {
                "kind": r["kind"],
                "name": r["name"],
                "revision": r["event"],
                "source": r["source"],
                **({"value": json.loads(r["body"])["value"]} if values else {}),
            }
            for r in rows
        ]

    def put(self, kind: str, name: str, value: Any, source: str = "agent") -> int:
        if kind not in {"note", "document", "file", "record"}:
            raise ValueError("Unknown library type")
        return self.record(kind, {"name": name, "value": value, "source": source})

    def close(self) -> None:
        self.db.close()
