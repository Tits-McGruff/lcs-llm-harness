"""Keep private, immutable native saves alongside the versioned memory timeline."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

from .store import Data, Store


def archive(store: Store, directory: Path, files: dict[str, tuple[int, int]]) -> Data:
    versions: Data = {}
    for name, (size, modified) in files.items():
        path = directory / name
        if path.is_symlink() or size > 64 * 1024 * 1024:
            continue
        content = path.read_bytes()
        if len(content) != size or path.stat().st_mtime_ns != modified:
            raise BlockingIOError("Save changed during copy")
        digest = hashlib.sha256(content).hexdigest()
        root = store.directory / "checkpoints"
        root.mkdir(exist_ok=True)
        target = root / digest
        if not target.exists():
            staging = target.with_suffix(".part")
            staging.write_bytes(content)
            staging.replace(target)
        versions[name] = digest
    return versions


def selected(store: Store, at: int) -> tuple[Path, str]:
    checkpoint = store.event(at)
    files = checkpoint["body"].get("archived", {})
    if checkpoint["kind"] != "checkpoint" or len(files) != 1:
        raise ValueError("Choose a checkpoint event with one archived native save")
    return archived(store.directory, files)


def archived(directory: Path, files: Data) -> tuple[Path, str]:
    if len(files) != 1:
        raise ValueError("Expected one native save")
    name, digest = next(iter(files.items()))
    if Path(name).name != name or not name.lower().endswith(".dat") or not re.fullmatch("[0-9a-f]{64}", digest):
        raise ValueError("Invalid checkpoint entry")
    path = directory / "checkpoints" / digest
    if path.is_symlink() or not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
        raise ValueError("Missing or changed checkpoint")
    return path, name


def restore_operational(store: Store, checkpoint: Data | None) -> list[int]:
    """Restore working state to the save boundary. Learning and code are independent."""
    if not checkpoint or not checkpoint["body"].get("archived") or not store.latest("assistant", checkpoint["id"]):
        return []
    boundary = checkpoint["id"]
    changed = store.db.execute(
        "SELECT DISTINCT kind,name FROM revisions WHERE event>? AND kind IN ('note','record')", (boundary,)
    ).fetchall()
    restored = []
    for kind, name in changed:
        if kind == "note" and name.startswith("knowledge/"):
            continue
        value = store.item(kind, name, boundary)
        if value != store.item(kind, name):
            restored.append(store.put(kind, name, value, f"rollback to checkpoint #{boundary}"))
    return restored
