"""Read LCS progress from stable terminal evidence only. Never infer success from a command."""

from __future__ import annotations

import re
from datetime import date

from . import lcs
from .screen import Screen
from .store import Data, Store

_MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
_DATE = re.compile(r"\b([A-Za-z]{3})[a-z]*\.?\s+(\d{1,2}),\s*(\d{4})\b")
_FUNDS = re.compile(r"\bMoney:\s*\$?(-?[\d,]+)\s*$")
_LAW = re.compile(r"◄([─O]{5})►")
_COUNTS = {
    "Active Liberals": "active",
    "Hostages": "hostages",
    "Hospital": "hospital",
    "Justice System": "justice",
    "Sleepers": "sleepers",
    "The Dead": "deaths",
    "Away": "away",
}


def observe(frame: Screen) -> Data:
    if len(frame.lines) != 25 or frame.width != 80:
        return {}
    lines = frame.lines
    title = lines[0].strip()
    if lcs.at_base(frame):
        m = _DATE.search(title)
        cash = _FUNDS.search(title)
        if not m or not cash:
            return {}
        try:
            stamp = date(int(m[3]), _MONTHS.index(m[1].lower()) + 1, int(m[2])).isoformat()
            funds = int(cash[1].replace(",", ""))
        except ValueError:
            return {}
        return {
            "view": "base",
            "date": stamp,
            "money": funds,
            "squad_visible": sum(bool(re.match(r"^[1-6] \S", line)) for line in lines[2:8]),
        }
    if title == "Review your Liberals and Assemble Squads" and "SQUAD NAME" in lines[1]:
        counts = {
            _COUNTS[m[1]]: int(m[2])
            for line in lines[2:21]
            if (m := re.fullmatch(r"[1-7] - (.+) \((\d+)\)", line.strip())) and m[1] in _COUNTS
        }
        if "active" in counts:
            return {"view": "review", **counts}
    if title == "Active Liberals" and "CODE NAME" in lines[1] and "SQUAD / ACTIVITY" in lines[1]:
        rows = [line for line in lines[2:22] if re.match(r"^[A-Z] - \S", line)]
        return {"view": "roster", "rows": len(rows)}
    if title == "The Triumph of the Liberal Agenda" and lines[23].strip() in {
        "The country has achieved Elite Liberal status!",
        "The country has achieved Liberal status!",
    }:
        return {"view": "ending", "outcome": "victory", "level": "elite" if "Elite" in lines[23] else "liberal"}
    if title == "The Abject Failure of the Liberal Agenda" and re.search("Reaganified|Stalinized", lines[23], re.I):
        return {"view": "ending", "outcome": "defeat"}
    if title == "The Status of the Liberal Agenda" and "GENERAL SUMMARY" in lines[2]:
        if not lines[10].startswith("House:") or not lines[11].startswith("Senate:"):
            return {}
        positions = [m[1].index("O") for line in lines[14:22] for m in _LAW.finditer(line) if m[1].count("O") == 1]
        result: Data = {"view": "agenda"}
        if len(positions) == 22:
            result.update(elite_laws=positions.count(0), law_steps_remaining=sum(positions), laws=positions)
        for chamber, line in (("house", lines[10]), ("senate", lines[11])):
            if m := re.search(r":\s*(\d+)Lib\+", line):
                result[chamber + "_elite"] = int(m[1])
        # Read the elite color from the legend on this screen. Don't assume a palette.
        elite = next((attr for y, x, n, attr in frame.runs if y == 23 and x == 0 and n >= 5), None)
        if elite is not None and lines[23].startswith("Elite Liberal"):
            result["court_elite"] = sum(y in range(4, 13) and x == 60 and attr == elite for y, x, n, attr in frame.runs)
            result["executive_elite"] = sum(
                y in range(5, 9) and x == 25 and attr == elite for y, x, n, attr in frame.runs
            )
        return result
    return {}


def project(store: Store, frame: Screen, event: int, origin: str) -> None:
    values = observe(frame)
    if not values:
        return
    old = store.get("progress", {})
    view = values["view"]
    previous = old.get(view, {})
    if origin != "restore" and all(previous.get(k) == v for k, v in values.items()):
        return
    if origin == "restore":
        old = {}
    measurement = {"screen": event, "turn": store.stats["turns"], "origin": origin, **values}
    if view != "base" and old.get("base"):
        measurement["last_base_date"] = old["base"]["date"]
    store.record("progress", measurement, state={"progress": {**old, view: measurement}})
