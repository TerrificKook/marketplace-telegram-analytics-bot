from __future__ import annotations

import logging
from datetime import timedelta

from aiogram import Bot, Dispatcher, Router
from aiogram.filters import Command, CommandObject
from aiogram.types import Message
from sqlalchemy import func, select

from app.config import settings
from app.db import AsyncSessionLocal
from app.models import Client, MarketplaceAccount, Subscription
from app.reports import (
    build_dead_report,
    build_full_report,
    build_lowstock_report,
    build_sales_report,
    build_stocks_report,
    build_top_report,
    last_days_bounds,
    local_day_bounds,
)
from app.repositories import (
    extend_subscription,
    get_active_client_for_telegram,
    get_or_create_user,
    log_usage,
)


logger = logging.getLogger(__name__)
router = Router()


HELP_TEXT = """Команды:
/today - продажи сегодня
/yesterday - продажи вчера
/week - продажи за 7 дней
/month - продажи за 30 дней
/stocks - текущие остатки
/lowstock - низкие остатки
/dead - товары без продаж за 30 дней
/top - топ товаров
/report - сводный отчет

Админ:
/admin_clients - список клиентов
/admin_extend <client_id> <days> - продлить подписку"""


@router.message(Command("start"))
async def start_handler(message: Message) -> None:
    if message.from_user is None:
        return
    async with AsyncSessionLocal() as session:
        await get_or_create_user(
            session,
            telegram_user_id=message.from_user.id,
            username=message.from_user.username,
            first_name=message.from_user.first_name,
            last_name=message.from_user.last_name,
        )
        await log_usage(session, command="/start", telegram_user_id=message.from_user.id)
        await session.commit()
    await message.answer(
        "Бот подключен. Если клиент уже добавлен в базу, используйте /report. "
        "Список команд: /help"
    )


@router.message(Command("help"))
async def help_handler(message: Message) -> None:
    await _log_command(message, "/help")
    await message.answer(HELP_TEXT)


@router.message(Command("today"))
async def today_handler(message: Message) -> None:
    start, end = local_day_bounds(0)
    await _send_client_report(message, "/today", build_sales_report, "Продажи сегодня", start, end)


@router.message(Command("yesterday"))
async def yesterday_handler(message: Message) -> None:
    start, end = local_day_bounds(-1)
    await _send_client_report(message, "/yesterday", build_sales_report, "Продажи вчера", start, end)


@router.message(Command("week"))
async def week_handler(message: Message) -> None:
    start, end = last_days_bounds(7)
    await _send_client_report(message, "/week", build_sales_report, "Продажи за 7 дней", start, end)


@router.message(Command("month"))
async def month_handler(message: Message) -> None:
    start, end = last_days_bounds(30)
    await _send_client_report(message, "/month", build_sales_report, "Продажи за 30 дней", start, end)


@router.message(Command("stocks"))
async def stocks_handler(message: Message) -> None:
    await _send_client_report(message, "/stocks", build_stocks_report)


@router.message(Command("lowstock"))
async def lowstock_handler(message: Message) -> None:
    await _send_client_report(message, "/lowstock", build_lowstock_report)


@router.message(Command("dead"))
async def dead_handler(message: Message) -> None:
    await _send_client_report(message, "/dead", build_dead_report)


@router.message(Command("top"))
async def top_handler(message: Message) -> None:
    start, end = last_days_bounds(30)
    await _send_client_report(message, "/top", build_top_report, start, end, "Топ товаров за 30 дней")


@router.message(Command("report"))
async def report_handler(message: Message) -> None:
    await _send_client_report(message, "/report", build_full_report)


@router.message(Command("admin_clients"))
async def admin_clients_handler(message: Message) -> None:
    if not _is_admin(message):
        await message.answer("Эта команда доступна только админу.")
        return
    await _log_command(message, "/admin_clients")
    async with AsyncSessionLocal() as session:
        clients = (await session.scalars(select(Client).order_by(Client.id))).all()
        lines = ["Клиенты:"]
        if not clients:
            lines.append("Пока клиентов нет.")
        for client in clients:
            ends_at = await session.scalar(
                select(func.max(Subscription.ends_at)).where(Subscription.client_id == client.id)
            )
            accounts_count = await session.scalar(
                select(func.count(MarketplaceAccount.id)).where(
                    MarketplaceAccount.client_id == client.id
                )
            )
            sub_text = ends_at.date().isoformat() if ends_at else "нет"
            lines.append(
                f"{client.id}. {client.name} | TG {client.owner_telegram_user_id} | "
                f"активен: {client.is_active} | до: {sub_text} | аккаунтов: {accounts_count}"
            )
    await _answer_long(message, "\n".join(lines))


@router.message(Command("admin_extend"))
async def admin_extend_handler(message: Message, command: CommandObject) -> None:
    if not _is_admin(message):
        await message.answer("Эта команда доступна только админу.")
        return
    args = (command.args or "").split()
    if len(args) != 2 or not args[0].isdigit() or not args[1].isdigit():
        await message.answer("Формат: /admin_extend <client_id> <days>")
        return
    client_id = int(args[0])
    days = int(args[1])
    async with AsyncSessionLocal() as session:
        await log_usage(
            session,
            command="/admin_extend",
            telegram_user_id=message.from_user.id if message.from_user else None,
        )
        subscription = await extend_subscription(session, client_id, days)
        await session.commit()
    await message.answer(
        f"Подписка клиента {client_id} продлена до {subscription.ends_at.date().isoformat()}."
    )


async def _send_client_report(message: Message, command: str, builder, *args) -> None:
    if message.from_user is None:
        return
    async with AsyncSessionLocal() as session:
        client = await get_active_client_for_telegram(session, message.from_user.id)
        await log_usage(
            session,
            command=command,
            telegram_user_id=message.from_user.id,
            client_id=client.id if client else None,
        )
        await session.commit()
        if client is None:
            await message.answer(
                "Активный клиент не найден. Проверьте, что клиент добавлен и подписка активна."
            )
            return
        text = await builder(session, client, *args)
    await _answer_long(message, text)


async def _log_command(message: Message, command: str) -> None:
    async with AsyncSessionLocal() as session:
        await log_usage(
            session,
            command=command,
            telegram_user_id=message.from_user.id if message.from_user else None,
        )
        await session.commit()


def _is_admin(message: Message) -> bool:
    return bool(message.from_user and message.from_user.id in settings.admin_telegram_ids)


async def _answer_long(message: Message, text: str) -> None:
    max_len = 3900
    if len(text) <= max_len:
        await message.answer(text)
        return
    for start in range(0, len(text), max_len):
        await message.answer(text[start : start + max_len])


async def start_bot_polling() -> None:
    if not settings.bot_token:
        raise RuntimeError("BOT_TOKEN не задан.")
    bot = Bot(token=settings.bot_token)
    dispatcher = Dispatcher()
    dispatcher.include_router(router)
    try:
        await dispatcher.start_polling(bot)
    finally:
        await bot.session.close()

