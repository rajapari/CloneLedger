"""The FastAPI application."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from cloneledger.api import audit, auth, health
from cloneledger.config import Settings, get_settings
from cloneledger.db.session import make_engine


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    engine = make_engine(settings.database_url)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        engine.dispose()

    app = FastAPI(title="CloneLedger API", version="0.1.0", lifespan=lifespan)
    app.state.settings = settings
    app.state.engine = engine
    for module in (health, auth, audit):
        app.include_router(module.router)
    return app
