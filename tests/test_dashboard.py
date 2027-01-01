import json
import secrets

import httpx
import pytest

from lcs_harness.campaign import Registry
from lcs_harness.cli import private_address
from lcs_harness.config import Experiment, NewCampaign, Settings
from lcs_harness.screen import Screen
from lcs_harness.web import create_app, snapshot, updates

TOKEN = secrets.token_urlsafe()
AUTH = {"Authorization": "Bearer " + TOKEN}


async def test_dashboard_authentication_origin_and_asset_types(settings: Settings):
    settings.profile("llama.cpp").model = "configured-model"
    settings.profile("llama.cpp").context = 16384
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(settings, TOKEN)), base_url="http://localhost"
    ) as client:
        assert (await client.get("/")).status_code == 200
        assert (await client.get("/api/setup")).status_code == 401
        assert (await client.post("/api/campaigns", json={})).status_code == 401
        assert (await client.get("/api/setup", headers={**AUTH, "origin": "http://elsewhere"})).status_code == 403
        res = await client.get("/api/setup", headers=AUTH)
        assert res.status_code == 200
        assert res.json()["defaults"]["model"] == "configured-model"
        assert res.json()["defaults"]["context"] == 16384
        assert TOKEN not in res.text and "key_env" not in res.text
        assert res.headers["cache-control"] == "no-store"
        assert (await client.get("/static/style.css")).headers["content-type"].startswith("text/css")
        assert (await client.get("/static/missing")).status_code == 404
        assert (await client.get("/api/campaigns/invalid", headers=AUTH)).status_code == 404
        assert (await client.get("/api/setup", headers={"Authorization": "Bearer wrong"})).status_code == 401


async def test_controls_replay_export_and_separate_copies(settings: Settings):
    app = create_app(settings, TOKEN)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1", headers=AUTH) as client,
    ):
        res = await client.post("/api/campaigns", json={"config": {"name": "First"}, "manual": True})
        assert res.status_code == 200
        first = res.json()
        path = "/api/campaigns/" + first["id"]
        assert first["status"] == "ready"
        assert (await client.post(path + "/keys", json={"keys": ["z"]})).status_code == 409
        assert (await client.post(path + "/control/unknown")).status_code == 409
        assert (await client.post(path + "/control/pause")).json()["status"] == "paused"
        config = {**first["config"], "objective": "Try a different plan"}
        await client.post(path + "/amend", json={"config": config, "message": "Try another direction"})
        assert (await client.get(path)).json()["config"]["objective"] == config["objective"]
        hits = (await client.get(path + "/events", params={"q": "another direction"})).json()
        assert len(hits) == 1 and hits[0]["kind"] == "message"
        at = hits[0]["id"]
        replay = (await client.get(f"{path}/replay/{at}")).json()
        assert replay["events"][0] == hits[0]
        assert (await client.get(path + "/replay/0")).status_code == 409
        assert not (await client.get(path + "/events", params={"q": "missing"})).json()
        assert (await client.get(path + "/events", params={"limit": 10000})).status_code == 422
        doc = (await client.get(path + "/item", params={"name": "docs/manual/001", "kind": "document"})).json()
        assert "guide" in doc["value"]
        res = await client.get(path + "/export")
        assert [json.loads(s)["id"] for s in res.text.splitlines()] == list(range(1, at + 1))
        assert TOKEN not in res.text
        assert (await client.post(path + "/control/stop")).json()["status"] == "stopped"
        assert (
            await client.post("/api/campaigns", json={"config": {"profile": "unknown", "name": "test"}})
        ).status_code == 409


async def test_recent_runs_respect_revision_and_playhead(settings: Settings):
    app = create_app(settings, TOKEN)
    registry = app.state.registry
    c = registry.create(NewCampaign(config=Experiment(name="Procedures")))
    db = c.store
    spec = {"steps": [{"keys": ["a"]}]}
    written = db.put("procedure", "visit", spec, "from previous")

    def attempt(output):
        tool = db.record("tool", {"name": "procedure"})
        batch = db.record("batch", {"procedure": "visit"})
        if output is None:
            return batch
        return db.record("result", {"tool": tool, "name": "procedure", "output": output})

    success = attempt({"sent": 1})
    lost = attempt(None)
    blocked = attempt({"interrupted": "Wrong menu", "sent": 0})
    revised = db.put("procedure", "visit", spec)
    for _ in range(9):
        attempt({"sent": 0, "captures": [{"count": 2}]})
    last = db.last_id
    db.put("procedure", "visit", None)
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test", headers=AUTH
        ) as client:

            async def entry(at):
                return (
                    await client.get(
                        f"/api/campaigns/{c.id}/item", params={"kind": "procedure", "name": "visit", "at": at}
                    )
                ).json()

            assert (await entry(written))["runs"] == []
            assert (await entry(success - 1))["runs"][0]["state"] == "No result"
            old = await entry(blocked)
            assert old["source"] == "from previous"
            assert [r["id"] for r in old["runs"]] == [blocked, lost, success]
            assert [r["state"] for r in old["runs"]] == ["Interrupted", "No result", "Finished"]
            assert old["runs"][0]["reason"] == "Wrong menu"
            assert old["runs"][-1]["inspections"] == old["runs"][-1]["captures"] == 0
            assert (await entry(revised))["runs"] == []
            assert len((await entry(last))["runs"]) == 8
            assert (await entry(last))["runs"][0]["captures"] == 1
            assert await entry(db.last_id) == {"value": None}
    finally:
        await registry.close()


async def test_live_delta_and_historical_item_visibility(settings: Settings):
    registry = Registry(settings)
    campaign = registry.create(NewCampaign(config=Experiment(name="test")))
    try:
        stream = updates(campaign)
        first = json.loads(await anext(stream))
        assert first["screen"] is None
        frame = Screen(4, ("grid",))
        campaign.game.record(frame, "agent")
        seq = campaign.store.put("note", "scratchpad", "At the start")
        packet = json.loads(await anext(stream))
        assert packet["items"][0]["revision"] == seq
        assert packet["screen"]["body"]["screen"]["lines"] == ["grid"]
        await stream.aclose()
        campaign.game.record(Screen(4, ("next",)), "agent")
        campaign.store.put("note", "scratchpad", "Updated")
        old = snapshot(campaign.store, seq)
        assert old["screen"] == packet["screen"] and old["items"] == packet["items"]
    finally:
        await registry.close()


def test_lan_binding_is_explicit_and_private():
    for value in ("0.0.0.0", "8.8.8.8", "224.0.0.9", "::", "127.0.0.1"):
        with pytest.raises(ValueError):
            private_address(value)
    assert private_address("192.168.4.2") == "192.168.4.2"
    assert private_address("100.64.1.2") == "100.64.1.2"
