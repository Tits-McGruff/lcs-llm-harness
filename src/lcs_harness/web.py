"""A same-origin dashboard and authenticated JSON/stream interface."""

from __future__ import annotations

import asyncio
import hmac
import time
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit

from fastapi import FastAPI, Query, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import Field

from .campaign import Campaign, Registry
from .config import Experiment, NewCampaign, Settings, Strict
from .inference import Inference
from .store import Data, Store, encode

STATIC = Path(__file__).parent / "static"


class Keys(Strict):
    keys: list[str] = Field(min_length=1, max_length=128)


class Amendment(Strict):
    message: str = Field(default="", max_length=4000)
    config: Experiment | None = None


def snapshot(store: Store, at: int) -> Data:
    events = store.events(before=at + 1, activity=True, limit=100)
    events.extend(store.events(kind="input", before=at + 1, limit=7))
    events.sort(key=lambda e: e["id"], reverse=True)
    if at and (not events or events[0]["id"] != at):
        events.insert(0, store.event(at))
    return {
        "seq": at,
        "screen": store.latest("screen", at),
        "assistant": store.latest("assistant", at),
        "items": store.items(at, values=False),
        "events": events,
    }


async def updates(c: Campaign) -> AsyncGenerator[str]:
    """Each browser gets its own cursor. The SQLite journal fills gaps on reconnect."""
    seq = c.store.last_id
    yield encode({"state": c.info(), **snapshot(c.store, seq)}) + "\n"
    signature = None
    last = 0.0
    while True:
        await asyncio.sleep(0.1)
        if c.status in {"manual", "paused"} and c.game.terminal:
            await asyncio.shield(c.sample())
        agent = c.agent
        now = time.monotonic()
        key = (
            c.store.last_id,
            c.status,
            agent.phase if agent else None,
            tuple(len(s) for s in agent.streaming.values()) if agent else (),
        )
        if signature == key and now - last < 1:
            continue
        packet: Data = {"state": c.info()}
        if c.store.last_id != seq:
            events = c.store.events(after=seq, limit=80, forward=True)
            if events:
                packet["events"] = events[::-1]
                seq = events[-1]["id"]
                if any(e["kind"] in ("document", "note", "procedure", "script", "record") for e in events):
                    packet["items"] = c.store.items(seq, values=False)
                for event in events:
                    if event["kind"] in ("screen", "assistant"):
                        packet[event["kind"]] = event
        signature = key if seq == c.store.last_id else None
        last = now
        yield encode(packet) + "\n"


async def export(store: Store) -> AsyncGenerator[str]:
    high = store.last_id
    last = 0
    while last < high:
        events = store.events(after=last, before=high + 1, forward=True, limit=100)
        if not events:
            break
        yield "".join(encode(e) + "\n" for e in events)
        last = events[-1]["id"]
        await asyncio.sleep(0)


def create_app(settings: Settings, token: str) -> FastAPI:
    if len(token) < 20 or not token.isascii():
        raise ValueError("Use a random dashboard token of at least 20 ASCII characters")
    registry = Registry(settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        try:
            yield
        finally:
            await registry.close()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.registry = registry

    @app.middleware("http")
    async def guard(request: Request, call_next):
        if request.url.path.startswith("/api"):
            supplied = request.headers.get("authorization", "").encode("utf-8")
            if not hmac.compare_digest(supplied, f"Bearer {token}".encode()):
                return JSONResponse({"detail": "Enter the access code from the launcher."}, status_code=401)
            if (origin := request.headers.get("origin")) and urlsplit(origin).netloc != request.headers["host"]:
                return JSONResponse({"detail": "Use the dashboard origin"}, status_code=403)
            if (
                request.headers.get("content-length", "0").isdigit()
                and int(request.headers.get("content-length", "0")) > 2_100_000
            ):
                return JSONResponse({"detail": "Request too large"}, status_code=413)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
            "object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
        )
        return response

    @app.exception_handler(KeyError)
    async def missing(request: Request, exc: KeyError):
        return JSONResponse({"detail": str(exc)}, status_code=404)

    @app.exception_handler(ValueError)
    @app.exception_handler(OSError)
    @app.exception_handler(RuntimeError)
    async def invalid(request: Request, exc: Exception):
        return JSONResponse({"detail": str(exc)[:800]}, status_code=409)

    @app.get("/")
    async def index():
        return FileResponse(STATIC / "index.html")

    @app.get("/api/setup")
    async def setup():
        default = settings.profile("llama.cpp")
        return {
            "profiles": {
                name: {"endpoint": p.base_url, "model": p.model, "context": p.context}
                for name, p in settings.profiles.items()
            },
            "game": bool(settings.game_dir and (settings.game_dir / "crimesquad.exe").is_file()),
            "defaults": Experiment(name="New campaign", model=default.model, context=default.context).model_dump(),
            "campaigns": registry.entries(),
        }

    @app.get("/api/models")
    async def models(profile: str):
        backend = Inference(settings.profile(profile))
        try:
            return await backend.models()
        except Exception as exc:
            raise ValueError(
                f"Model discovery failed ({type(exc).__name__}). You can enter a model ID manually."
            ) from exc
        finally:
            await backend.close()

    @app.post("/api/campaigns")
    async def create(spec: NewCampaign):
        return registry.create(spec).info()

    @app.get("/api/campaigns/{ident}")
    async def info(ident: str):
        return registry.get(ident).info()

    @app.post("/api/campaigns/{ident}/control/{action}")
    async def control(ident: str, action: str):
        campaign = registry.get(ident)
        await campaign.control(action)
        return campaign.info()

    @app.post("/api/campaigns/{ident}/keys")
    async def manual(ident: str, payload: Keys):
        campaign = registry.get(ident)
        await campaign.manual_keys(payload.keys)
        return campaign.info()

    @app.post("/api/campaigns/{ident}/amend")
    async def change(ident: str, payload: Amendment):
        campaign = registry.get(ident)
        await campaign.amend(message=payload.message, config=payload.config)
        return campaign.info()

    @app.get("/api/campaigns/{ident}/live")
    async def live(ident: str):
        return StreamingResponse(updates(registry.get(ident)), media_type="application/x-ndjson")

    @app.get("/api/campaigns/{ident}/events")
    async def events(
        ident: str,
        q: Annotated[str, Query(max_length=256)] = "",
        kind: str = "",
        before: int | None = None,
        after: int = 0,
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
        forward: bool = False,
    ):
        return registry.get(ident).store.events(
            query=q, kind=kind, before=before, after=after, limit=limit, forward=forward
        )

    @app.get("/api/campaigns/{ident}/replay/{at}")
    async def replay(ident: str, at: int):
        store = registry.get(ident).store
        if not 1 <= at <= store.last_id:
            raise ValueError("Outside this recording")
        return snapshot(store, at)

    @app.get("/api/campaigns/{ident}/item")
    async def item(
        ident: str,
        kind: Literal["note", "document", "procedure", "script", "record"],
        name: str,
        at: Annotated[int | None, Query(ge=0, le=2**63 - 1)] = None,
    ):
        store = registry.get(ident).store
        end = store.last_id if at is None else at
        revision = store.revision(kind, name, end)
        if not revision or revision["body"]["value"] is None:
            return {"value": None}
        data = {"value": revision["body"]["value"], "source": revision["body"]["source"]}
        if kind == "procedure":
            data["source"] = revision["body"]["source"]
            data["runs"] = store.recent_runs(name, revision["id"], end)
        return data

    @app.get("/api/campaigns/{ident}/export")
    async def download(ident: str):
        return StreamingResponse(
            export(registry.get(ident).store),
            media_type="application/x-ndjson",
            headers={"Content-Disposition": f'attachment; filename="{ident}.ndjson"'},
        )

    @app.get("/static/{name}")
    async def asset(name: str):
        # Windows MIME registry mappings for .js can be text/plain.
        types = {"app.js": "text/javascript", "style.css": "text/css", "mark.svg": "image/svg+xml"}
        if name not in types:
            raise KeyError("Unknown asset")
        return FileResponse(STATIC / name, media_type=types[name])

    return app
