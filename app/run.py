from __future__ import annotations

import asyncio
import logging

import uvicorn

from app.bot import start_bot_polling
from app.config import settings
from app.logging_config import setup_logging


logger = logging.getLogger(__name__)


async def run_api() -> None:
    config = uvicorn.Config(
        "app.main:app",
        host="0.0.0.0",
        port=settings.port,
        log_config=None,
    )
    server = uvicorn.Server(config)
    await server.serve()


async def main() -> None:
    setup_logging()
    tasks = [asyncio.create_task(run_api(), name="fastapi")]
    if settings.bot_token:
        tasks.append(asyncio.create_task(start_bot_polling(), name="telegram_bot"))
    else:
        logger.warning("BOT_TOKEN не задан, Telegram-бот не запущен. FastAPI health остается доступен.")
    await asyncio.gather(*tasks)


if __name__ == "__main__":
    asyncio.run(main())

