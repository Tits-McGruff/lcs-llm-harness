"""Build a tiny local image and launch disposable containers on a campaign volume."""

import asyncio
import hashlib
import io
import subprocess
import tarfile
from functools import cache
from pathlib import Path

from .config import Workspace

GUEST = Path(__file__).with_name("guest")
SOURCES = ("Dockerfile", "bridge.py", "lcs/__init__.py")


@cache
def image() -> str:
    digest = hashlib.sha256()
    for name in SOURCES:
        digest.update((GUEST / name).read_bytes())
    return "lcs-workspace:" + digest.hexdigest()[:16]


def build(config: Workspace) -> None:
    # Only the three image sources cross the Docker build boundary.
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w:gz", format=tarfile.USTAR_FORMAT) as archive:
        for name in SOURCES:
            archive.add(GUEST / name, name)
    subprocess.run(
        [*config.docker(), "build", "--network=none", "--tag", image(), "-"],
        input=data.getvalue(),
        check=True,
        timeout=600,
    )


def command(config: Workspace, name: str, volume: str) -> list[str]:
    memory = f"{config.memory_mib}m"
    return [
        *config.docker(),
        "run",
        "--rm",
        "--init",
        "--interactive",
        "--pull=never",
        "--name",
        name,
        "--network=none",
        "--read-only",
        "--user=10001:10001",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--pids-limit=64",
        "--ulimit=fsize=16777216:16777216",
        "--ulimit=nofile=256:256",
        "--memory",
        memory,
        "--memory-swap",
        memory,
        "--cpus",
        str(config.cpus),
        "--tmpfs",
        "/tmp:rw,nosuid,nodev,size=64m",
        "--mount",
        f"type=volume,source={volume},target=/workspace",
        image(),
        f"{config.timeout}s",
        "python",
        "-IB",
        "/opt/bridge.py",
    ]


async def remove(config: Workspace, name: str) -> None:
    # Only the unique, short-lived container. Never delete the workspace.
    process = await asyncio.create_subprocess_exec(
        *config.docker(), "rm", "--force", name, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    )
    try:
        await asyncio.wait_for(process.wait(), 5)
    except TimeoutError:
        process.kill()
        await process.wait()


async def inspect(config: Workspace, *, volume: str = "") -> str:
    target = ("volume", "{{.Name}}", volume) if volume else ("image", "{{.Id}}", image())
    process = await asyncio.create_subprocess_exec(
        *config.docker(),
        target[0],
        "inspect",
        "--format",
        target[1],
        target[2],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        out, err = await asyncio.wait_for(process.communicate(), 20)
    except TimeoutError:
        process.kill()
        await process.wait()
        raise
    if volume and (process.returncode or out.decode().strip() != volume):
        raise ValueError(
            "Campaign volume unavailable. Check the configured Docker Engine and restore the volume if needed."
        )
    if process.returncode:
        raise ValueError(f"{err.decode(errors='replace').strip()} Run the workspace build command.")
    return out.decode().strip()
