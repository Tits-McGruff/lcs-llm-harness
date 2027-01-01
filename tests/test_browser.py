"""Headless UI regression with a controlled server, no real inference required."""

import asyncio
import os
import secrets
import socket
import sys

import pytest
import uvicorn
from playwright.async_api import async_playwright, expect

from lcs_harness.config import Settings
from lcs_harness.inference import Inference, Output
from lcs_harness.screen import GameExited, Screen
from lcs_harness.session import Session
from lcs_harness.store import encode
from lcs_harness.web import create_app


class Menu:
    def __init__(self):
        self.frame = Screen(80, ("Choose a Save File",) + ("",) * 24, ((0, 0, 18, 10),), title="Test menu")

    async def read(self):
        return self.frame

    async def press(self, key):
        if key == "Esc":
            raise GameExited
        self.frame = Screen(80, ("Choose a Save File", "Last key " + key) + ("",) * 23)
        return self.frame

    async def close(self):
        pass

    def alive(self):
        return True


@pytest.mark.skipif(os.getenv("LCS_TEST_BROWSER") != "1", reason="Pass --browser to scripts/validate.py")
async def test_browser_workflow(settings: Settings, monkeypatch):
    calls = 0

    async def connect(game: Session):
        if not game.terminal:
            game.terminal = Menu()
        game.record(await game.terminal.read(), "launch")

    async def models(client):
        return ["browser-test"]

    async def generate(client, messages, config, emit):
        nonlocal calls
        calls += 1
        output = Output(emit)
        output.add("reasoning", f"Investigating turn {calls}")
        if calls > 1:
            await asyncio.sleep(60)
        output.feed(
            {
                "choices": [
                    {
                        "finish_reason": "tool_calls",
                        "delta": {
                            "content": "Looking at menu",
                            "tool_calls": [
                                {
                                    "index": 0,
                                    "id": "first",
                                    "function": {
                                        "name": "memory",
                                        "arguments": encode({"action": "write", "text": "Log the new menu."}),
                                    },
                                },
                                {
                                    "index": 1,
                                    "id": "second",
                                    "function": {
                                        "name": "procedure",
                                        "arguments": encode(
                                            {
                                                "action": "save",
                                                "name": "survey",
                                                "steps": [{"keys": ["AB"], "inspect": [1], "capture": {"first": 2}}],
                                            }
                                        ),
                                    },
                                },
                                {
                                    "index": 2,
                                    "id": "third",
                                    "function": {
                                        "name": "procedure",
                                        "arguments": encode({"action": "run", "name": "survey"}),
                                    },
                                },
                            ],
                        },
                    }
                ]
            }
        )
        return output.result(messages)

    monkeypatch.setattr(Session, "connect", connect)
    monkeypatch.setattr(Inference, "models", models)
    monkeypatch.setattr(Inference, "generate", generate)
    token = secrets.token_urlsafe()
    app = create_app(settings, token)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        endpoint = f"http://127.0.0.1:{sock.getsockname()[1]}"
        server = uvicorn.Server(uvicorn.Config(app, log_level="warning", timeout_graceful_shutdown=3))
        task = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            async with asyncio.timeout(10):
                while not server.started and not task.done():
                    await asyncio.sleep(0.05)
            async with async_playwright() as pw:
                channel = os.getenv("LCS_BROWSER_CHANNEL", "chrome" if sys.platform == "win32" else "chromium")
                browser = await pw.chromium.launch(channel=channel)
                page = await browser.new_page()
                page.set_default_timeout(8000)
                errors = []
                page.on("pageerror", lambda e: errors.append(str(e)))

                def button(name):
                    return page.get_by_role("button", name=name, exact=True)

                await page.goto(endpoint)
                await page.get_by_label("Access code").fill(token)
                await button("Connect").click()
                await page.get_by_label("Campaign name").fill("Web test")
                await page.get_by_label("Objective").fill("Long objective " * 100)
                await button("Create & start").click()
                await expect(page.locator(".gridtext")).to_contain_text("Last key B")
                await expect(page.locator(".feed")).to_contain_text("Investigating turn 2")
                await button("Pause").click()
                await expect(button("Resume")).to_be_visible()
                await button("Notes").click()
                await expect(page.locator(".noteText")).to_contain_text("Log the new menu")
                await button("Procedures").click()
                await expect(page.locator(".usage")).to_contain_text("Agent-authored")
                await expect(page.locator(".usage button")).to_contain_text("Finished · 2 keys")
                await expect(page.locator(".usage button")).to_contain_text("1 inspection · 1 capture")
                await page.locator(".usage button").click()
                await expect(button("Back to live")).to_be_visible()
                await expect(page.locator(".gridtext")).to_contain_text("Last key B")
                await page.locator(".usage .reports summary").click()
                await expect(page.locator(".usage .reports pre").first).to_contain_text("Last key A")
                await expect(page.locator(".usage .reports pre").last).to_contain_text("Last key B")
                await page.locator(".library button.time").click()
                await expect(page.locator(".usage")).to_contain_text("No runs of this revision")
                await button("Back to live").click()
                await expect(page.locator(".usage button")).to_contain_text("Finished · 2 keys")
                await button("Activity").click()
                await page.get_by_label("Message agent").fill("Test message")
                await button("Send message").click()
                await expect(page.locator(".feed")).to_contain_text("Test message")
                await button("Campaign settings").click()
                await page.get_by_label("Objective").fill("Inspect controls")
                await button("Apply settings").click()
                await expect(page.locator(".objective")).to_contain_text("Inspect controls")
                await button("Take control").click()
                await page.locator(".console").click()
                await page.keyboard.press("c")
                await expect(page.locator(".gridtext")).to_contain_text("Last key c")
                await button("Return to agent").click()
                await expect(page.locator(".feed")).to_contain_text("Investigating turn 3")
                await button("Pause").click()
                await button("History").click()
                await page.get_by_label("Search history").fill("Last key A")
                await page.get_by_label("Event type").select_option("screen")
                await expect(page.locator(".hit")).to_have_count(1)
                await page.locator(".hit").first.click()
                await expect(page.locator(".gridtext")).to_contain_text("Last key A")
                await button("Next").click()
                await expect(page.locator(".gridtext")).to_contain_text("Last key B")
                await page.get_by_label("Replay step").select_option("note")
                await button("Previous").click()
                await expect(page.locator(".selected-event > summary")).to_contain_text("Memory")
                await page.set_viewport_size({"width": 350, "height": 680})
                await page.get_by_label("Replay step").select_option("procedure")
                assert await page.evaluate("document.documentElement.scrollWidth<=window.innerWidth")
                await button("Back to live").click()
                await expect(page.locator(".gridtext")).to_contain_text("Last key c")
                for width, height in [(1440, 900), (1000, 768), (768, 1024), (390, 844), (350, 680)]:
                    await page.set_viewport_size({"width": width, "height": height})
                    assert await page.evaluate("document.documentElement.scrollWidth<=window.innerWidth")
                    assert await page.locator(".objective").evaluate(
                        "el=>el.querySelector('b').getBoundingClientRect().right<=el.querySelector('span').getBoundingClientRect().left"
                    )
                await button("Expand terminal").click()
                await button("Terminal magnification").click()
                await expect(page.locator(".console")).to_have_class("console magnified")
                await button("Restore terminal").click()
                await button("Stop").click()
                await button("Stop campaign").click()
                await expect(page.locator(".notice")).to_contain_text("Game closed")
                original = next(iter(app.state.registry.active.values()))
                (original.game.directory / "fixture.dat").write_bytes(b"sample save")
                await page.reload()
                await expect(page.locator("h1")).to_have_text("Web test")
                await button("Campaigns").click()
                await button("Compare campaigns").click()
                comparison = page.get_by_role("dialog", name="Compare campaigns")
                await expect(comparison).to_contain_text("Blind")
                await expect(comparison).to_contain_text("Keys / batch")
                assert await comparison.evaluate("el=>el.scrollWidth<=el.clientWidth")
                await comparison.get_by_role("button", name="Web test").click()
                await button("New campaign").click()
                await page.get_by_label("Copy settings from").select_option(index=1)
                await expect(page.get_by_role("textbox", name="Objective", exact=True)).to_have_value(
                    "Inspect controls"
                )
                await expect(page.get_by_label("Campaign name")).not_to_have_value("Web test")
                await expect(page.get_by_text("Blind", exact=True)).to_be_visible()
                await page.get_by_text("Knowledge & inheritance", exact=True).click()
                await page.get_by_label("Starting game").select_option(value=original.id)
                await page.get_by_label("Campaign name").fill("Alternate")
                await page.get_by_label("Start immediately").uncheck()
                await button("Create").click()
                await expect(page.locator("h1")).to_have_text("Alternate")
                await button("Campaigns").click()
                await button("Compare campaigns").click()
                await expect(comparison).to_contain_text("Save from Web test")
                await expect(comparison.locator("section")).to_have_count(2)
                await page.get_by_label("Starting checkpoint").select_option(index=2)
                await expect(comparison.locator("section")).to_have_count(1)
                await expect(comparison.locator("section")).to_contain_text("Alternate")
                await page.get_by_label("Starting checkpoint").select_option("new")
                await expect(comparison.locator("section")).to_contain_text("Web test")
                await page.get_by_label("Starting checkpoint").select_option("")
                await page.get_by_label("Compare by").select_option("batch")
                await expect(comparison.locator("section").first).to_contain_text("Web test")
                await page.get_by_label("Filter campaigns").fill("ALTERNATE")
                await expect(comparison.get_by_role("status")).to_have_text("Showing 1 of 2 campaigns")
                await expect(comparison.locator("section")).to_contain_text("Alternate")
                assert await comparison.evaluate("el=>el.scrollWidth<=el.clientWidth")
                await button("Close").click()
                assert not errors
                await browser.close()
        finally:
            server.should_exit = True
            await task
