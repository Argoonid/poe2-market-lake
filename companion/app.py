from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from companion.api import characters, crafting, market, scans
from companion.container import CompanionContainer
from companion.paths import WEB_DIR


def create_app(enable_watchers: bool = True) -> FastAPI:
    container = CompanionContainer()

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        if enable_watchers:
            container.start_watchers(asyncio.get_running_loop())
        try:
            yield
        finally:
            if enable_watchers:
                container.stop_watchers()

    app = FastAPI(title="PoE 2 Companion Terminal", lifespan=lifespan)
    app.state.container = container

    app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")
    app.include_router(characters.router)
    app.include_router(scans.router)
    app.include_router(market.router)
    app.include_router(crafting.router)

    @app.get("/")
    def index() -> FileResponse:
        return FileResponse(WEB_DIR / "index.html")

    @app.websocket("/ws")
    async def ws_endpoint(ws: WebSocket) -> None:
        await container.hub.connect(ws)
        try:
            while True:
                await ws.receive_text()
        except WebSocketDisconnect:
            container.hub.disconnect(ws)

    return app


app = create_app()