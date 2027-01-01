"""Run the dashboard or exercise the same engine from a local command prompt."""

import argparse
import asyncio
import ipaddress
import os
import secrets
import socket
import sqlite3
import subprocess
import sys
import tempfile
import webbrowser
from contextlib import ExitStack, closing
from pathlib import Path

import httpx
import uvicorn
from filelock import FileLock, Timeout

from . import docker, lcs
from .campaign import Registry
from .config import Experiment, NewCampaign, Settings
from .inference import Inference
from .session import Session
from .store import Store, encode
from .web import STATIC, create_app


def access_token(settings: Settings) -> str:
    if supplied := os.getenv("LCS_HARNESS_TOKEN"):
        return supplied
    path = settings.data_dir / "dashboard.key"
    if not path.exists():
        with path.open("x", encoding="ascii") as stream:
            stream.write(secrets.token_urlsafe(32))
    return path.read_text(encoding="ascii").strip()


def private_address(requested: str) -> str:
    if requested == "auto":
        # Ask Windows for the route without transmitting data.
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))
            requested = s.getsockname()[0]
    address = ipaddress.IPv4Address(requested)
    if not any(
        address in ipaddress.ip_network(net)
        for net in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10")
    ):
        raise ValueError("Specify this PC's private IPv4 or Tailscale address after --lan")
    return str(address)


def serve(settings: Settings, args: argparse.Namespace) -> None:
    if not (STATIC / "app.js").is_file():
        raise ValueError("Dashboard missing. Run Start.cmd or npm run build in web first.")
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    host = str(ipaddress.IPv4Address(args.host or settings.dashboard.host))
    args.port = settings.dashboard.port if args.port is None else args.port
    if not 1 <= args.port <= 65535:
        raise ValueError("Dashboard port must be between 1 and 65535")
    addresses = [host]
    if args.lan and host != "0.0.0.0":
        lan_host = private_address(args.lan)
        if lan_host not in addresses:
            addresses.append(lan_host)
    token = access_token(settings)
    browser_host = "127.0.0.1" if host == "0.0.0.0" else host
    address = f"http://{browser_host}:{args.port}"
    link = address + "/#token=" + token
    with ExitStack() as stack:
        try:
            stack.enter_context(FileLock(settings.data_dir / ".server.lock", timeout=0))
        except Timeout as exc:
            # Open a second browser tab only after verifying the existing service.
            if not args.lan and browser_host == "127.0.0.1" and args.port == settings.dashboard.port:
                with httpx.Client(trust_env=False, timeout=4) as client:
                    res = client.get(address + "/api/setup", headers={"Authorization": "Bearer " + token})
                    if res.is_success and res.json().get("profiles"):
                        print(f"LCS Agent Lab is already running at {address}")
                        if args.open:
                            webbrowser.open(link)
                        return
            raise ValueError(
                "Dashboard already running for this data directory. Stop it before changing addresses."
            ) from exc

        app = create_app(settings, token)
        sockets = []
        for host in addresses:
            listener = stack.enter_context(socket.socket())
            if sys.platform == "win32":
                listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            listener.bind((host, args.port))
            listener.listen()
            sockets.append(listener)
        print(f"LCS Agent Lab   {address}\nAccess code    {token}\nData           {settings.data_dir}", flush=True)
        if addresses != ["127.0.0.1"]:
            print(
                f"Listening      {', '.join(addresses)}:{args.port}\n"
                "Use the access code. HTTP is unencrypted. Use only a trusted network or private VPN.",
                flush=True,
            )
        print("Press Ctrl+C to stop the dashboard. Use Stop in the dashboard to close a game.", flush=True)
        if args.open:
            webbrowser.open(link)
        config = uvicorn.Config(
            app, access_log=False, log_level="warning", proxy_headers=False, timeout_graceful_shutdown=8
        )
        uvicorn.Server(config).run(sockets=sockets)


async def smoke(settings: Settings) -> None:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="probe-", dir=settings.data_dir) as temp:
        root = Path(temp)
        lcs.stage(settings.installation, root / "game")
        store = Store(root)
        session = Session(store)
        try:
            await session.connect()
            print("Console       ", session.screen.title, "·", len(session.screen.runs), "colour spans")
            await session.press("Space", "operator")
            if "save file" not in session.screen.text:
                raise ValueError("Did not reach save name entry")
            print("Keyboard       Space opened save name entry")
        finally:
            await session.stop(force=True)
            store.close()


async def doctor(settings: Settings, args: argparse.Namespace) -> int:
    print("Python        ", sys.version.split()[0], sys.platform)
    print("Data          ", settings.data_dir)
    print("Game          ", settings.game_dir)
    problems = []
    try:
        print("Executable    ", lcs.check(settings.installation))
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute("CREATE VIRTUAL TABLE test USING fts5(content)")
        print("Database      ", sqlite3.sqlite_version, "FTS5")
        if args.game:
            await smoke(settings)
    except Exception as exc:
        problems.append(f"Game or storage check: {exc}")
    if not (STATIC / "app.js").is_file():
        problems.append("Run npm run build in web, or Start.cmd, to build the dashboard.")
    else:
        print("Dashboard      built")
    try:
        profile = settings.profile(args.profile)
        print("Endpoint      ", profile.base_url)
        client = Inference(profile)
        try:
            models = await client.models()
        finally:
            await client.close()
        print("Models        ", len(models), "available")
        if args.models:
            print("\n".join(models))
        if profile.model not in models:
            print("Select an available model in campaign settings.")
    except Exception as exc:
        problems.append(f"Inference discovery: {type(exc).__name__} {exc}")
    try:
        print(
            "Workspace     ",
            docker.image(),
            await docker.inspect(settings.workspace),
            settings.workspace.memory_mib,
            "MiB",
        )
    except (OSError, ValueError) as exc:
        problems.append(f"Docker workspace unavailable: {exc}")
    for problem in problems:
        print("Check         ", problem)
    return int(bool(problems))


def run_spec(settings: Settings, args: argparse.Namespace) -> NewCampaign | None:
    """Use the same campaign schema for interactive and command-line experiments."""
    overrides = {
        key: value for key, value in vars(args).items() if key in Experiment.model_fields and value is not None
    }
    if args.resume:
        if (
            overrides
            or args.checkpoint_from
            or args.checkpoint_at
            or args.manual
            or args.documents
            or args.inherit
            or args.inherit_from
        ):
            raise ValueError("Use --resume with --turns or --save-at-base only. Set other options on a new campaign.")
        return None
    if bool(args.inherit_from) != bool(args.inherit):
        raise ValueError("Use --inherit-from ID together with --inherit knowledge, software, learned, notes or both.")
    profile = settings.profile(overrides.get("profile", "llama.cpp"))
    config = Experiment.model_validate(
        {
            "name": "Headless campaign",
            "model": profile.model,
            "context": profile.context,
            "turn_limit": args.turns or 0,
            **overrides,
        }
    )
    return NewCampaign(
        config=config,
        manual=args.manual,
        documents=args.documents.read_text(encoding="utf-8-sig") if args.documents else "",
        checkpoint_from=args.checkpoint_from,
        checkpoint_at=args.checkpoint_at,
        inherit_from=args.inherit_from,
        inherit_knowledge=args.inherit in {"knowledge", "learned"},
        inherit_notes=args.inherit in {"notes", "both"},
        inherit_software=args.inherit in {"software", "both", "learned"},
    )


async def headless(settings: Settings, args: argparse.Namespace) -> int:
    spec = run_spec(settings, args)
    registry = Registry(settings)
    try:
        if spec is None:
            campaign = registry.get(args.resume)
            config = campaign.store.config
            if args.turns is not None:
                await campaign.amend(
                    config=Experiment.model_validate({**config.model_dump(), "turn_limit": args.turns})
                )
        else:
            campaign = registry.create(spec)
        print("Campaign", campaign.id, flush=True)
        await campaign.control("start")
        assert campaign.task
        await asyncio.shield(campaign.task)
        failed = (campaign.status == "stopped" and not campaign.game.saves) or (
            campaign.status == "paused" and not campaign.reason.startswith("Reached ")
        )
        if campaign.game.frame and lcs.at_base(campaign.game.screen) and args.save_at_base and not failed:
            await campaign.control("stop")
        print(encode(campaign.info()), flush=True)
        return int(failed)
    finally:
        await registry.close()


def parser() -> argparse.ArgumentParser:
    cli = argparse.ArgumentParser(prog="lcs-harness")
    cli.add_argument("--config", type=Path, default=Path("harness.local.toml"))
    commands = cli.add_subparsers(dest="command", required=True)
    server = commands.add_parser("serve", help="Open the local dashboard")
    server.add_argument("--host", help="Override the dashboard IPv4 listening address")
    server.add_argument("--port", type=int, help="Override the dashboard port")
    server.add_argument("--lan", nargs="?", const="auto", metavar="IP", help="Also bind a private IPv4 interface")
    server.add_argument("--open", action=argparse.BooleanOptionalAction, default=False, help="Open the desktop browser")
    commands.add_parser("workspace", help="Build the offline Python image for the local Docker Engine")
    check = commands.add_parser("doctor", help="Check files, local model discovery and storage")
    check.add_argument("--game", action="store_true", help="Launch a disposable game and test the keyboard")
    check.add_argument("--models", action="store_true")
    check.add_argument("--profile", default="llama.cpp")
    commands.add_parser("list", help="Show local campaign IDs and settings")
    run = commands.add_parser("run", help="Run a campaign in this console without the dashboard")
    run.add_argument("--resume", metavar="ID")
    run.add_argument("--checkpoint-at", type=int, help="Use an archived checkpoint event in the source campaign")
    run.add_argument("--checkpoint-from", metavar="ID", help="Start an independent run on a stopped campaign's save")
    run.add_argument("--inherit-from", metavar="ID", help="Copy part of another campaign's library")
    run.add_argument("--inherit", choices=("notes", "software", "both", "knowledge", "learned"))
    run.add_argument("--name")
    run.add_argument("--model")
    run.add_argument("--profile")
    run.add_argument("--context", type=int)
    run.add_argument("--max-tokens", type=int)
    run.add_argument("--temperature", type=float)
    run.add_argument("--top-p", type=float)
    run.add_argument("--top-k", type=int)
    run.add_argument("--seed", type=int)
    run.add_argument("--prompt-mode", choices=("guided", "neutral", "replace"))
    run.add_argument("--reasoning-history", choices=("profile", "omit", "reasoning", "reasoning_content"))
    run.add_argument("--memory-policy", choices=("recent", "handoff"))
    run.add_argument("--delay", type=float, help="Seconds between model turns")
    run.add_argument("--reasoning")
    run.add_argument("--objective")
    run.add_argument("--system-prompt")
    run.add_argument("--manual", action="store_true")
    run.add_argument("--documents", type=Path, metavar="FILE", help="Add a UTF-8 text file as a reference")
    run.add_argument("--turns", type=int)
    run.add_argument("--save-at-base", action="store_true")
    return cli


def main() -> int:
    args = parser().parse_args()
    try:
        settings = Settings.load(args.config.resolve())
        if args.command == "serve":
            serve(settings, args)
        elif args.command == "workspace":
            docker.build(settings.workspace)
            print("Workspace", docker.image(), asyncio.run(docker.inspect(settings.workspace)))
        elif args.command == "doctor":
            return asyncio.run(doctor(settings, args))
        elif args.command == "run":
            return asyncio.run(headless(settings, args))
        elif args.command == "list":
            for row in Registry(settings).entries():
                print(row["id"], row["status"], row["config"]["name"], row["config"]["model"])
    except KeyboardInterrupt:
        return 130
    except (ValueError, KeyError, OSError, RuntimeError, subprocess.SubprocessError, httpx.HTTPError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0
