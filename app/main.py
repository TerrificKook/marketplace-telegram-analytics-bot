from __future__ import annotations

from fastapi import FastAPI
from sqlalchemy import text

from app.config import settings
from app.db import AsyncSessionLocal
from app.logging_config import setup_logging


setup_logging()

app = FastAPI(title=settings.app_name)


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok", "app": settings.app_name}


@app.get("/ready")
async def ready() -> dict[str, str]:
    async with AsyncSessionLocal() as session:
        await session.execute(text("select 1"))
    return {"status": "ready"}

