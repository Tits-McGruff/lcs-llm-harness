"""Opt-in test for a host process disappearing mid-menu. Never attaches to a user game."""

import os
import secrets
import socket
import subprocess
import sys
import tempfile
import time
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path

import httpx
import pytest

from lcs_harness import lcs
from lcs_harness.windows import WindowsTerminal


@contextmanager
def host(config: Path) -> Generator[httpx.Client]:
    with socket.socket() as socket_probe:
        socket_probe.bind(("127.0.0.1", 0))
        port = socket_probe.getsockname()[1]
    token = secrets.token_urlsafe()
    server = subprocess.Popen(
        [sys.executable, "-m", "lcs_harness", "--config", str(config), "serve", "--port", str(port)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        env={**os.environ, "LCS_HARNESS_TOKEN": token},
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    try:
        with httpx.Client(
            base_url=f"http://127.0.0.1:{port}/api/",
            headers={"Authorization": "Bearer " + token},
            timeout=25,
            trust_env=False,
        ) as client:
            deadline = time.monotonic() + 25
            while time.monotonic() < deadline:
                if server.poll() is not None:
                    raise RuntimeError(server.communicate()[1].decode(errors="replace"))
                try:
                    if client.get("setup").status_code == 200:
                        break
                except httpx.ConnectError:
                    time.sleep(0.1)
            else:
                raise TimeoutError("Test dashboard failed to start")
            yield client
    finally:
        if server.poll() is None:
            server.kill()
        server.communicate(timeout=10)


@pytest.mark.skipif(sys.platform != "win32" or not os.getenv("LCS_TEST_DIR"), reason="Set LCS_TEST_DIR for real LCS")
def test_web_host_restart_recovers_same_game_and_history():
    work = Path(".tooling").resolve()
    work.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="host-", dir=work) as folder:
        root = Path(folder)
        config = root / "host.toml"
        config.write_text(f"game_dir = '{Path(os.environ['LCS_TEST_DIR']).resolve()}'\n")
        try:
            with host(config) as api:
                created = api.post("campaigns", json={"config": {"name": "Reconnect"}}).raise_for_status().json()
                path = f"campaigns/{created['id']}"
                api.post(path + "/control/manual").raise_for_status()
                api.post(path + "/keys", json={"keys": ["Space", "Robin"]}).raise_for_status()
                before = api.get(path + "/events?kind=screen&limit=1").raise_for_status().json()[0]
                assert before["body"]["screen"]["lines"][2] == "Robin"
                old = api.get(path + "/events?kind=process").raise_for_status().json()[0]["body"]
                assert not old["reattached"]
            with host(config) as api:
                assert api.get(path).raise_for_status().json()["status"] == "paused"
                api.post(path + "/control/manual").raise_for_status()
                after = api.get(path + "/events?kind=screen&limit=1").raise_for_status().json()[0]
                new = api.get(path + "/events?kind=process").raise_for_status().json()[0]["body"]
                assert old["pid"] == new["pid"] and new["reattached"]
                assert before["body"]["screen"] == after["body"]["screen"]
                assert api.post(path + "/control/stop").status_code == 409
                assert api.post(path + "/control/discard").raise_for_status().json()["status"] == "stopped"
        finally:
            for exe in root.glob("var/campaigns/*/game/" + lcs.EXECUTABLE):
                if process := WindowsTerminal.existing(exe):
                    process.terminate()
                    process.wait(5)
