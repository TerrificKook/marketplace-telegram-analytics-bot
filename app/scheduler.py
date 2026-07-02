from __future__ import annotations

import asyncio
import logging

from apscheduler.schedulers.asyncio import AsyncIOScheduler

from app.config import settings
from app.tasks import (
    check_low_stock_alerts,
    check_subscriptions,
    send_daily_reports,
    sync_all_clients,
)


logger = logging.getLogger(__name__)


async def run_scheduler() -> None:
    scheduler = AsyncIOScheduler(timezone=settings.app_timezone)
    scheduler.add_job(sync_all_clients, "cron", hour=6, minute=0, id="sync_all_clients")
    scheduler.add_job(
        send_daily_reports,
        "cron",
        hour=settings.daily_report_hour,
        minute=settings.daily_report_minute,
        id="send_daily_reports",
    )
    scheduler.add_job(
        check_low_stock_alerts,
        "cron",
        hour="10-20/4",
        minute=0,
        id="check_low_stock_alerts",
    )
    scheduler.add_job(check_subscriptions, "cron", hour=7, minute=30, id="check_subscriptions")
    scheduler.start()
    logger.info("Scheduler started")
    await asyncio.Event().wait()

