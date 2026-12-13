from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from .adapters.client import Gateway
from .api.routes import router
from .core.config import BASE, Settings
from .storage.store import Store


def create_app(settings=None, transport=None):
    @asynccontextmanager
    async def lifespan(app):
        cfg = settings or Settings()
        app.state.cfg = cfg
        app.state.store = Store(cfg.data_dir / cfg.data_mode)
        gw = Gateway(cfg, transport)
        app.state.gateway = gw
        async with (
            gw.http,
            httpx.AsyncClient(trust_env=False, timeout=60) as model,
            httpx.AsyncClient(trust_env=False) as portal,
        ):
            app.state.model = model
            app.state.portal = portal
            yield

    app = FastAPI(title="制造业 ChatBI", lifespan=lifespan)
    app.include_router(router)
    app.mount("/static", StaticFiles(directory=BASE / "app/static"))
    return app


app = create_app()
