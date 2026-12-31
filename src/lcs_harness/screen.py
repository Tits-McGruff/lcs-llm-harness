"""Terminal boundary. Coordinates stored in observations are zero-based."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from itertools import groupby
from typing import Any, Protocol

NAMED_KEYS = frozenset(
    [
        "Enter",
        "Esc",
        "Space",
        "Tab",
        "Backspace",
        "Up",
        "Down",
        "Left",
        "Right",
        "Home",
        "End",
        "PageUp",
        "PageDown",
        "Delete",
        "Insert",
    ]
    + [f"F{i}" for i in range(1, 13)]
)
COLORS = [
    "black",
    "navy",
    "green",
    "teal",
    "maroon",
    "purple",
    "olive",
    "silver",
    "gray",
    "blue",
    "lime",
    "cyan",
    "red",
    "magenta",
    "yellow",
    "white",
]


KEY_NAMES = {key.casefold(): key for key in NAMED_KEYS}
KEY_NAMES.update({"escape": "Esc", "return": "Enter", "spacebar": "Space", "pgup": "PageUp", "pgdn": "PageDown"})


def expand_keys(keys: list[str], limit: int = 128) -> list[str]:
    """A whole literal word is convenient in name entry. text: escapes a named key."""
    result = []
    if not keys:
        raise ValueError("Supply at least one key")
    for key in keys:
        if key.casefold() in KEY_NAMES:
            result.append(KEY_NAMES[key.casefold()])
        else:
            word = key.removeprefix("text:")
            if not word or not word.isascii() or not word.isprintable():
                raise ValueError("Use printable ASCII or a named key")
            result.extend(word)
        if len(result) > limit:
            raise ValueError(f"At most {limit} keys per call")
    return result


@dataclass(frozen=True)
class Screen:
    width: int
    lines: tuple[str, ...]
    # Runs other than normal silver on black, including backgrounds on blank cells.
    runs: tuple[tuple[int, int, int, int], ...] = ()
    cursor: tuple[int, int] | None = None
    title: str = ""

    @classmethod
    def from_cells(
        cls,
        width: int,
        height: int,
        stride: int,
        chars: str,
        attributes: list[int],
        cursor: tuple[int, int] | None,
        title: str,
    ) -> Screen:
        if stride < width or min(len(chars), len(attributes)) < stride * height:
            raise ValueError("Short console read")
        lines = []
        runs = []
        for row in range(height):
            offset = row * stride
            lines.append(chars[offset : offset + width].replace("\x00", " ").rstrip(" "))
            start = 0
            for attr, group in groupby(attributes[offset : offset + width]):
                size = sum(1 for _ in group)
                if attr & 0x4000:  # COMMON_LVB_REVERSE_VIDEO
                    attr = (attr & 15) << 4 | ((attr >> 4) & 15)
                if (attr & 255) != 7:
                    runs.append((row, start, size, attr & 255))
                start += size
        return cls(width, tuple(lines), tuple(runs), cursor, title)

    @property
    def text(self) -> str:
        return "\n".join(self.lines)

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def restore(cls, data: dict[str, Any]) -> Screen:
        return cls(
            data["width"],
            tuple(data["lines"]),
            tuple((r, x, n, a) for r, x, n, a in data["runs"]),
            (data["cursor"][0], data["cursor"][1]) if data["cursor"] else None,
            data["title"],
        )

    def describe(self, max_runs: int = 140) -> str:
        """Keep the text grid intact. Group same-colour spans outside it."""
        cursor = f" cursor row {self.cursor[1] + 1} col {self.cursor[0] + 1}" if self.cursor else ""
        colors: dict[int, list[str]] = {}
        for r, x, n, a in self.runs[:max_runs]:
            colors.setdefault(a, []).append(f"{r + 1}:{x + 1}" + (f"-{x + n}" if n > 1 else ""))
        legend = []
        for attr, spans in colors.items():
            style = COLORS[attr & 15] + (" on " + COLORS[attr >> 4] if attr >> 4 else "")
            legend.append(style + " " + ",".join(spans))
        if len(self.runs) > max_runs:
            legend.append("Further colors omitted here. Use observe for a range of rows.")
        styles = "\n".join(legend) or "default"
        return (
            f"{self.title} {self.width}x{len(self.lines)}{cursor}\n"
            f"<screen>\n{self.text}\n</screen>\nColors (row:columns, default silver on black)\n{styles}"
        )

    def rows(self, first: int, last: int) -> Screen:
        if not 1 <= first <= last <= len(self.lines):
            raise ValueError(f"Rows must be between 1 and {len(self.lines)}")
        return Screen(
            self.width,
            self.lines[first - 1 : last],
            tuple((r - first + 1, x, n, a) for r, x, n, a in self.runs if first <= r + 1 <= last),
            title=f"Rows {first}-{last} (renumbered)",
        )


class Terminal(Protocol):
    async def read(self) -> Screen: ...
    async def press(self, key: str) -> Screen: ...
    async def close(self) -> None: ...
    def alive(self) -> bool: ...


class GameExited(Exception):
    """The game closed independently or in response to a key."""
