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
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        state = {
            key: json.loads(value)
            for key, value in db.execute(
                "SELECT name,body FROM state WHERE name IN ('stats','status','reason','updated','config','mode','progress')"
            )
        }
        if "stats" in state:
            include_procedure_stats(db, state["stats"])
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
        procedures=0,
        procedure_writes=0,
        procedure_tests=0,
        procedure_finishes=0,
        procedure_keys=0,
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
        stats["procedures"] += int(bool(data.get("procedure")))
    elif kind == "procedure" and data.get("source") == "agent" and data.get("value") is not None:
        stats["procedure_writes"] += 1
    elif kind == "result" and data["name"] == "procedure":
        output = data["output"]
        if output.get("rehearsal"):
            stats["procedure_tests"] += 1
        elif not output.get("interrupted") and (output.get("sent") or output.get("captures")):
            stats["procedure_finishes"] += 1
            stats["procedure_keys"] += output.get("sent", 0)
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


def include_procedure_stats(db: sqlite3.Connection, stats: Data) -> None:
    if "procedure_finishes" in stats:
        return
    # Old recordings counted invocations only. Derive outcomes from tool receipts without rewriting history.
    for key in ("procedure_writes", "procedure_tests", "procedure_finishes", "procedure_keys"):
        stats[key] = 0
    for kind, body in db.execute(
        "SELECT kind,body FROM events WHERE kind='procedure' OR (kind='result' AND json_extract(body,'$.name')='procedure')"
    ):
        accumulate(stats, kind, json.loads(body))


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
        self.stats = self.get("stats", empty_stats())
        if "procedure_finishes" not in self.stats:
            include_procedure_stats(self.db, self.stats)
            with self.db:
                self.db.execute("UPDATE state SET body=? WHERE name='stats'", (encode(self.stats),))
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
            if kind in ("note", "procedure", "document", "script", "record"):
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

    def terminal_trace(self, after: int, limit: int) -> list[Data]:
        """Preserve lifecycle boundaries and unmatched key intents in recorded sequences."""
        rows = self.db.execute(
            "SELECT * FROM events WHERE id>? AND kind IN ('screen','input','process','exit','interruption') "
            "AND (kind!='screen' OR json_extract(body,'$.transient') IS NOT 1) "
            "ORDER BY id LIMIT ?",
            (after, limit),
        )
        return [unpack(row) for row in rows]

    def events(
        self,
        *,
        query: str = "",
        kind: str = "",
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
        if kind:
            sql += "AND e.kind=? "
            args.append(kind)
        if activity:
            sql += "AND e.kind NOT IN ('input','screen','batch','window','runtime','created','process','document','request','manifest','progress') "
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

    def recent_runs(self, name: str, revision: int, at: int) -> list[Data]:
        """Only live invocations of the revision visible at the playhead. A missing result stays unknown."""
        batches = self.db.execute(
            """
            SELECT b.id AS batch, r.id AS result, r.body FROM events b
            LEFT JOIN events r ON r.id=(
                SELECT id FROM events WHERE kind='result' AND id>b.id AND id<=? ORDER BY id LIMIT 1
            )
            WHERE b.kind='batch' AND b.id>? AND b.id<=? AND json_extract(b.body,'$.procedure')=?
            ORDER BY b.id DESC LIMIT 8
            """,
            (at, revision, at, name),
        )
        runs = []
        for row in batches:
            batch = row["batch"]
            result = json.loads(row["body"]) if row["body"] else {}
            # Dispatch is serial. After a crash the next result can belong to a later tool.
            if result.get("name") != "procedure" or not revision < result.get("tool", 0) < batch:
                runs.append({"id": batch, "state": "No result"})
                continue
            output = result["output"]
            reason = output.get("interrupted") or output.get("error")
            if output.get("exit"):
                state = "Game exited"
            elif reason:
                state = "Interrupted"
            elif output.get("sent") or output.get("captures"):
                state = "Finished"
            else:
                state = "No action"
            runs.append(
                {
                    "id": row["result"],
                    "state": state,
                    "sent": output.get("sent"),
                    "reason": reason,
                    "inspections": len(output.get("inspected", [])),
                    "captures": len(output.get("captures", [])),
                }
            )
        return runs

    def items(self, at: int | None = None, *, values: bool = True) -> list[Data]:
        # The historical projection uses the last revision *at the playhead*, including deletions.
        select = "e.body" if values else "NULL"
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
        if kind not in {"note", "procedure", "document", "script", "record"}:
            raise ValueError("Unknown library type")
        return self.record(kind, {"name": name, "value": value, "source": source})

    def close(self) -> None:
        self.db.close()
