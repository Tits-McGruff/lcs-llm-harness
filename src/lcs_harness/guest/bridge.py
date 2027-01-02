"""Serve the local Python package while one shell is running. Only this process owns host stdio."""

import base64
import contextlib
import hashlib
import json
import os
import socketserver
import stat
import subprocess
import sys
import tempfile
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


def inherit():
    """Copy while the parent is quiescent. No user code runs with /parent mounted."""
    if sys.platform != "linux":
        raise RuntimeError("Linux volume required")
    source = Path("/parent/software")
    with contextlib.ExitStack() as stack:
        folder = os.open("/parent", os.O_RDONLY | os.O_DIRECTORY)
        stack.callback(os.close, folder)
        fcntl.flock(folder, fcntl.LOCK_SH | fcntl.LOCK_NB)
        if source.is_symlink() or not source.is_dir():
            sys.exit("Expected a real software/ directory in the source volume")
        subprocess.run(["cp", "-a", "/parent/software/.", "software/"], check=True)


def snapshot(known):
    """Record changes for replay. The volume owns the full files and inheritance."""
    if sys.platform != "linux":
        raise RuntimeError("Linux volume required")
    errors = []

    def problem(exc):
        if len(errors) < 3:
            errors.append(str(exc)[:140])

    for folder, dirs, files in os.walk(".", onerror=problem):
        dirs[:] = sorted(d for d in dirs if d not in {"__pycache__", ".git", ".cache"})
        if folder == "." and "software" in dirs:
            dirs.insert(0, dirs.pop(dirs.index("software")))
        for name in sorted(files):
            path = Path(folder, name)
            try:
                info = path.lstat()
                if not stat.S_ISREG(info.st_mode):
                    continue
                label = str(path)
                label.encode()
                value = {"size": info.st_size, "executable": bool(info.st_mode & 0o111)}
                if info.st_size <= 131072:
                    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as file:
                        data = file.read(131073)
                    if len(data) != info.st_size:
                        raise OSError(f"File changed during snapshot: {label}")
                    if known.get(label) == [hashlib.sha256(data).hexdigest(), value["executable"]]:
                        send(op="file", name=label, unchanged=True)
                        continue
                    try:
                        value["text"] = data.decode()
                    except UnicodeError:
                        value["base64"] = base64.b64encode(data).decode("ascii")
                else:
                    value["modified_ns"] = info.st_mtime_ns
                send(op="file", name=label, value=value)
            except (OSError, UnicodeError) as exc:
                problem(exc)
    return "; ".join(errors)[:300]


class GameCall(socketserver.StreamRequestHandler):
    """Serialize requests from local scripts and their subprocesses."""

    timeout = 4

    def handle(self):
        line = self.rfile.readline(1024 * 1024)
        if not line.endswith(b"\n"):
            self.wfile.write(b'{"error":"Split this request into smaller messages"}\n')
            return
        request = json.loads(line)
        if not isinstance(request, dict) or request.get("op") not in ("grid", "history", "play", "memory"):
            self.wfile.write(b'{"error":"Unknown game call"}\n')
            return
        send(op=request["op"], args=request.get("args", {}))
        self.wfile.write(sys.stdin.buffer.readline())


def main():
    if sys.platform != "linux":
        sys.exit("Run the workspace bridge inside its Linux container.")
    if sys.argv[1:] == ["--inherit"]:
        return inherit()
    args = json.loads(sys.stdin.buffer.readline())
    # A command from a disconnected host may still be winding down.
    folder = os.open(".", os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(folder, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        sys.exit("Previous workspace command is still running. Check its effects before continuing.")
    seed(args["seed"])
    send(op="ready")
    with (
        socketserver.UnixStreamServer("/tmp/lcs.sock", GameCall) as server,
        tempfile.NamedTemporaryFile(dir=".", prefix=".lcs-output-", suffix=".log", delete=False) as output,
    ):
        server.timeout = 0.025
        with subprocess.Popen(
            ["/bin/bash", "-c", args["command"]], stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT
        ) as shell:
            while shell.poll() is None:
                server.handle_request()
            status = shell.returncode
        output.seek(0)
        preview = output.read(65537)
        sys.stderr.buffer.write(preview[:65536])
        sys.stderr.buffer.flush()
    log = Path(output.name)
    if len(preview) <= 65536:
        log.unlink(missing_ok=True)
    warning = snapshot(args["known"])
    peak = None
    with contextlib.suppress(OSError, ValueError):
        peak = int(Path("/sys/fs/cgroup/memory.peak").read_text())
    send(
        op="exit",
        exit_code=status,
        warning=warning,
        peak_bytes=peak,
        output_file=log.name if len(preview) > 65536 else None,
    )


if __name__ == "__main__":
    main()
