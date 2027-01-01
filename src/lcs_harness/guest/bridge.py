"""Run a shell with ordinary stdio. Two inherited descriptors carry the lcs protocol."""

import base64
import contextlib
import json
import os
import stat
import subprocess
import sys
from pathlib import Path

if sys.platform == "linux":
    import fcntl


def send(**packet):
    print(json.dumps(packet, ensure_ascii=False), flush=True)


def seed(files):
    # Exclusive creation also makes an interrupted first launch safe to resume.
    for name, entry in files.items():
        path = Path(name)
        if path.parts[:1] != ("software",) or ".." in path.parts:
            raise ValueError("Only portable files belong in software/")
        path.parent.mkdir(parents=True, exist_ok=True)
        data = entry["text"].encode() if "text" in entry else base64.b64decode(entry["base64"])
        try:
            with path.open("xb") as stream:
                stream.write(data)
        except FileExistsError:
            if not path.is_file() or path.stat().st_size != len(data) or path.read_bytes() != data:
                raise ValueError(f"Existing file differs: {path}") from None
        path.chmod(0o755 if entry.get("executable") else 0o644)


def snapshot():
    """Capture small files for version history. Never follow links or open device nodes."""
    total = 0
    count = 0
    errors = []

    def problem(exc):
        errors.append(str(exc)[:140])

    for folder, dirs, files in os.walk(".", onerror=problem):
        dirs[:] = sorted(d for d in dirs if d not in {"__pycache__", ".git", ".cache"})
        if folder == "." and "software" in dirs:
            dirs.insert(0, dirs.pop(dirs.index("software")))
        count += len(dirs) + len(files)
        if count > 512:
            return "Too many files to display (512 entries)."
        for name in sorted(files):
            path = Path(folder, name)
            try:
                info = path.lstat()
                if not stat.S_ISREG(info.st_mode):
                    continue
                label = str(path)
                label.encode()
                value = {"size": info.st_size, "executable": bool(info.st_mode & 0o111)}
                if info.st_size <= 131072 and total + info.st_size <= 2097152:
                    with path.open("rb") as file:
                        data = file.read(131073)
                    total += len(data)
                    try:
                        value["text"] = data.decode()
                    except UnicodeError:
                        value["base64"] = base64.b64encode(data).decode("ascii")
                send(op="file", name=label, value=value)
            except (OSError, UnicodeError) as exc:
                problem(exc)
    return "; ".join(errors)[:300]


def main():
    if sys.platform != "linux":
        sys.exit("Run the workspace bridge inside its Linux container.")
    args = json.loads(sys.stdin.buffer.readline())
    # A command from a disconnected host may still be winding down.
    folder = os.open(".", os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(folder, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        sys.exit("Previous workspace command is still running. Check its effects before continuing.")
    seed(args["seed"])
    send(op="ready")
    source, target = os.dup(0), os.dup(1)
    # A shell pipe or redirected stdout never becomes a game command.
    status = subprocess.call(
        ["/bin/bash", "-c", args["command"]],
        env=os.environ | {"LCS_IN": str(source), "LCS_OUT": str(target)},
        stdin=subprocess.DEVNULL,
        stdout=sys.stderr,
        pass_fds=(source, target),
    )
    warning = snapshot()
    peak = None
    with contextlib.suppress(OSError, ValueError):
        peak = int(Path("/sys/fs/cgroup/memory.peak").read_text())
    send(op="exit", exit_code=status, warning=warning, peak_bytes=peak)


if __name__ == "__main__":
    main()
