from __future__ import annotations

import logging
from datetime import timedelta

from aiogram import Bot
from sqlalchemy import select

from app.analytics import get_low_stock_products
from app.config import settings
from app.db import AsyncSessionLocal
from app.models import Alert, Client, Subscription, utcnow
from app.reports import build_full_report, short_name
from app.repositories import get_active_clients
from app.services.sync import sync_all_clients as sync_all_clients_service


logger = logging.getLogger(__name__)


async def sync_all_clients() -> dict[str, int]:
    async with AsyncSessionLocal() as session:
        result = await sync_all_clients_service(session)
        await session.commit()
        return result


async def send_daily_reports() -> dict[str, int]:
    if not settings.bot_token:
        raise RuntimeError("BOT_TOKEN не задан.")
    bot = Bot(token=settings.bot_token)
    sent = 0
    errors = 0
    try:
        async with AsyncSessionLocal() as session:
            clients = await get_active_clients(session)
            for client in clients:
                try:
                    text = await build_full_report(session, client, include_ai=True)
                    await bot.send_message(client.owner_telegram_user_id, text)
                    sent += 1
                except Exception as exc:
                    errors += 1
                    logger.exception("Daily report failed for client %s: %s", client.id, exc)
        return {"sent": sent, "errors": errors}
    finally:
        await bot.session.close()


async def check_low_stock_alerts() -> dict[str, int]:
    if not settings.bot_token:
        raise RuntimeError("BOT_TOKEN не задан.")
    bot = Bot(token=settings.bot_token)
    sent = 0
    try:
        async with AsyncSessionLocal() as session:
            clients = await get_active_clients(session)
            for client in clients:
                items = await get_low_stock_products(session, client.id)
                if not items:
                    continue
                lines = [f"Низкие остатки: {client.name}"]
                lines.extend(f"- {short_name(item['name'])}: {item['quantity']} шт." for item in items[:10])
                text = "\n".join(lines)
                await bot.send_message(client.owner_telegram_user_id, text)
                sent += 1
                for item in items:
                    session.add(
                        Alert(
                            client_id=client.id,
                            product_id=item["product_id"],
                            alert_type="low_stock",
                            severity="warning",
                            message=f"{item['name']}: {item['quantity']} шт.",
                            is_sent=True,
                            sent_at=utcnow(),
                        )
                    )
            await session.commit()
        return {"sent": sent}
    finally:
        await bot.session.close()


async def check_subscriptions() -> dict[str, int]:
    now = utcnow()
    deactivated = 0
    async with AsyncSessionLocal() as session:
        expired = (
            await session.scalars(
                select(Subscription).where(
                    Subscription.is_active.is_(True),
                    Subscription.ends_at < now,
                )
            )
        ).all()
        for subscription in expired:
            subscription.is_active = False
            client = await session.get(Client, subscription.client_id)
            if client is not None:
                active_count = (
                    await session.execute(
                        select(Subscription.id).where(
                            Subscription.client_id == client.id,
                            Subscription.is_active.is_(True),
                            Subscription.ends_at >= now,
                        )
                    )
                ).first()
                if active_count is None:
                    client.is_active = False
                    deactivated += 1
        await session.commit()
    return {"expired_subscriptions": len(expired), "deactivated_clients": deactivated}

