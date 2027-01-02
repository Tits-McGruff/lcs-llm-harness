"""Run the locked engineering checks. Opt in to installed game, browser and online checks."""

import argparse
import os
import sys
from pathlib import Path
from zipfile import ZipFile

from launch import ROOT, TOOLS, WEB, javascript, run, setup


def verify_distribution() -> None:
    wheel = max((ROOT / "dist").glob("lcs_llm_harness-*.whl"), key=lambda p: p.stat().st_mtime_ns)
    assets = {"lcs_harness/static/" + n for n in ("app.js", "index.html", "mark.svg", "style.css")}
    assets.update("lcs_harness/guest/" + n for n in ("Dockerfile", "bridge.py", "lcs/__init__.py"))
    with ZipFile(wheel) as archive:
        names = set(archive.namelist())
        if missing := assets - names:
            raise ValueError(f"Missing dashboard files in wheel: {sorted(missing)}")
        for name in names - assets:
            if name.startswith("lcs_harness/") and name.endswith(".py"):
                continue
            if name.partition("/")[0].endswith(".dist-info"):
                continue
            raise ValueError(f"Unexpected file in wheel: {name}")
    print(f"Checked {len(names)} packaged files including all dashboard assets.")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--game", metavar="DIRECTORY", type=Path)
    parser.add_argument("--test-save", type=Path, help="Copy a known LCS save for an independent restore check")
    parser.add_argument("--browser", action="store_true")
    parser.add_argument(
        "--docker", action="store_true", help="Build the workspace image and run offline Docker integration tests"
    )
    parser.add_argument("--audit", action="store_true")
    parser.add_argument("--ci", action="store_true", help="Reinstall JS dependencies from scratch")
    args = parser.parse_args()
    if args.test_save:
        if not args.game or args.test_save.suffix.casefold() != ".dat" or not args.test_save.is_file():
            parser.error("--test-save requires --game and an existing LCS .dat file")
        os.environ["LCS_TEST_SAVE"] = str(args.test_save.resolve())
    uv = setup()
    run(uv, "sync", "--locked")
    npm = javascript(force=args.ci)
    run(uv, "lock", "--check")
    run(npm, "run", "check", cwd=WEB)
    run(npm, "run", "format:check", cwd=WEB)
    if args.game:
        os.environ["LCS_TEST_DIR"] = str(args.game.resolve())
    if args.browser:
        os.environ["LCS_TEST_BROWSER"] = "1"
    env = ROOT / ".venv" / ("Scripts" if sys.platform == "win32" else "bin")

    def check(command: str, *options: str):
        run(env / (command + (".exe" if sys.platform == "win32" else "")), *options)

    check("ruff", "check", ".")
    check("ruff", "format", "--check", ".")
    check("ty", "check")
    check("ty", "check", "--python-platform", "linux", "--python-version", "3.14", "src/lcs_harness/guest")
    if args.docker:
        run(env / ("python.exe" if sys.platform == "win32" else "python"), "-m", "lcs_harness", "workspace")
        os.environ["LCS_TEST_DOCKER"] = "1"
    check("pytest", "--cov=lcs_harness", "--cov-branch", "--cov-report=term-missing:skip-covered")
    run(uv, "build", "--wheel")
    verify_distribution()
    if args.audit:
        requirements = TOOLS / "audit-requirements.txt"
        TOOLS.mkdir(exist_ok=True)
        run(
            uv,
            "export",
            "--quiet",
            "--locked",
            "--no-dev",
            "--no-emit-project",
            "--format",
            "requirements-txt",
            "--output-file",
            requirements,
        )
        check(
            "pip-audit",
            "--disable-pip",
            "--require-hashes",
            "--cache-dir",
            str(TOOLS / "audit-cache"),
            "-r",
            str(requirements),
        )
        run(npm, "audit", "--audit-level=high", cwd=WEB)
    print("Validation complete.")


if __name__ == "__main__":
    main()
