"""Source checkout bootstrap. Uses only the standard library of the system Python."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "web"
TOOLS = ROOT / ".tooling"
UV_VERSION = "0.13.8"


def run(*args: str | Path, cwd: Path = ROOT) -> None:
    subprocess.run(list(args), cwd=cwd, check=True)


def uv_path() -> Path:
    installed = shutil.which("uv")
    if installed:
        return Path(installed)
    folder = TOOLS / "bootstrap"
    local = folder / ("bin/uv.exe" if os.name == "nt" else "bin/uv")
    if not local.exists():
        print("Installing uv into .tooling for this checkout...", flush=True)
        run(
            sys.executable,
            "-m",
            "pip",
            "install",
            "--no-deps",
            "--disable-pip-version-check",
            "--only-binary=:all:",
            "--target",
            folder,
            f"uv=={UV_VERSION}",
        )
    if not local.exists() and (folder / "Scripts" / "uv.exe").exists():
        return folder / "Scripts" / "uv.exe"
    if not local.exists():
        raise RuntimeError("Install uv on PATH and rerun the launcher.")
    return local


def javascript(*, force: bool = False) -> Path:
    npm = shutil.which("npm.cmd" if os.name == "nt" else "npm")
    if not npm:
        raise RuntimeError("Install Node.js with npm to build the local dashboard.")
    lock = WEB / "package-lock.json"
    stamp = WEB / "node_modules" / ".package-lock.json"
    if force or not stamp.exists() or stamp.stat().st_mtime < lock.stat().st_mtime:
        run(npm, "ci", "--no-audit", "--no-fund", cwd=WEB)
    bundle = ROOT / "src" / "lcs_harness" / "static" / "app.js"
    sources = [*WEB.glob("*.ts"), *WEB.glob("*.tsx"), *WEB.glob("*.json")]
    if force or not bundle.exists() or any(p.stat().st_mtime > bundle.stat().st_mtime for p in sources):
        run(npm, "run", "build", cwd=WEB)
    return Path(npm)


def setup(dev: bool = False) -> Path:
    os.environ.setdefault("UV_CACHE_DIR", str(TOOLS / "uv-cache"))
    os.environ.setdefault("npm_config_cache", str(TOOLS / "npm-cache"))
    os.environ.setdefault("UV_LINK_MODE", "copy")
    uv = uv_path()
    run(uv, "sync", "--locked", *([] if dev else ["--no-dev", "--inexact"]))
    return uv


def main() -> int:
    try:
        setup()
        javascript()
        python = ROOT / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        return subprocess.call([str(python), "-m", "lcs_harness", *sys.argv[1:]], cwd=ROOT)
    except (OSError, RuntimeError, subprocess.CalledProcessError) as exc:
        print(f"Setup failed. {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
