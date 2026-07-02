from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncSession

from app.analytics import (
    detect_sales_drop,
    get_dead_products,
    get_latest_stocks,
    get_low_stock_products,
    get_sales_summary,
    get_top_products,
)
from app.config import settings
from app.models import Client
from app.services.ai_summary import generate_ai_summary


def local_now() -> datetime:
    return datetime.now(ZoneInfo(settings.app_timezone))


def local_day_bounds(offset_days: int = 0) -> tuple[datetime, datetime]:
    now = local_now()
    start = (now + timedelta(days=offset_days)).replace(hour=0, minute=0, second=0, microsecond=0)
    end = start + timedelta(days=1)
    return start.astimezone(timezone.utc), end.astimezone(timezone.utc)


def last_days_bounds(days: int) -> tuple[datetime, datetime]:
    end = local_now()
    start = end - timedelta(days=days)
    return start.astimezone(timezone.utc), end.astimezone(timezone.utc)


async def build_sales_report(
    session: AsyncSession,
    client: Client,
    title: str,
    date_from: datetime,
    date_to: datetime,
) -> str:
    summary = await get_sales_summary(session, client.id, date_from, date_to)
    return "\n".join(
        [
            title,
            f"Клиент: {client.name}",
            f"Продажи: {money(summary['revenue'])}",
            f"Количество: {summary['quantity']} шт.",
            f"Операций: {summary['sales_count']}",
            f"Среднее в день: {money(summary['avg_revenue_per_day'])} / {summary['avg_quantity_per_day']:.1f} шт.",
        ]
    )


async def build_stocks_report(session: AsyncSession, client: Client, limit: int = 20) -> str:
    stocks = await get_latest_stocks(session, client.id, limit=limit)
    lines = [f"Остатки: {client.name}"]
    if not stocks:
        lines.append("Данных по остаткам пока нет. Запустите синхронизацию.")
        return "\n".join(lines)
    total = sum(item["quantity"] for item in stocks)
    lines.append(f"Всего в показанных товарах: {total} шт.")
    lines.append("")
    lines.extend(_product_stock_lines(stocks))
    return "\n".join(lines)


async def build_lowstock_report(session: AsyncSession, client: Client) -> str:
    items = await get_low_stock_products(session, client.id)
    lines = [f"Низкие остатки: {client.name}"]
    if not items:
        lines.append("Критически низких остатков не найдено.")
        return "\n".join(lines)
    lines.extend(_product_stock_lines(items))
    return "\n".join(lines)


async def build_dead_report(session: AsyncSession, client: Client) -> str:
    items = await get_dead_products(session, client.id)
    lines = [f"Без продаж 30 дней: {client.name}"]
    if not items:
        lines.append("Товаров с остатком и без продаж за 30 дней не найдено.")
        return "\n".join(lines)
    for item in items:
        last_sale = item["last_sold_at"].date().isoformat() if item["last_sold_at"] else "не было"
        lines.append(
            f"- {short_name(item['name'])}: {item['quantity']} шт., последняя продажа: {last_sale}"
        )
    return "\n".join(lines)


async def build_top_report(
    session: AsyncSession,
    client: Client,
    date_from: datetime,
    date_to: datetime,
    title: str = "Топ товаров",
) -> str:
    items = await get_top_products(session, client.id, date_from, date_to)
    lines = [f"{title}: {client.name}"]
    if not items:
        lines.append("Продаж за период пока нет.")
        return "\n".join(lines)
    for index, item in enumerate(items, start=1):
        lines.append(
            f"{index}. {short_name(item['name'])}: {money(item['revenue'])}, {item['quantity']} шт."
        )
    return "\n".join(lines)


async def build_full_report(
    session: AsyncSession,
    client: Client,
    *,
    include_ai: bool = True,
) -> str:
    yesterday_from, yesterday_to = local_day_bounds(-1)
    week_from, week_to = last_days_bounds(7)
    yesterday = await get_sales_summary(session, client.id, yesterday_from, yesterday_to)
    week = await get_sales_summary(session, client.id, week_from, week_to)
    top = await get_top_products(session, client.id, week_from, week_to, limit=5)
    low = await get_low_stock_products(session, client.id, limit=5)
    dead = await get_dead_products(session, client.id, limit=5)
    drop = await detect_sales_drop(session, client.id)

    lines = [
        f"Сводный отчет: {client.name}",
        "",
        f"Вчера: {money(yesterday['revenue'])}, {yesterday['quantity']} шт.",
        f"7 дней: {money(week['revenue'])}, {week['quantity']} шт.",
        "",
        "Топ товаров:",
    ]
    if top:
        lines.extend(
            f"- {short_name(item['name'])}: {money(item['revenue'])}, {item['quantity']} шт."
            for item in top
        )
    else:
        lines.append("- пока нет продаж")

    lines.append("")
    lines.append("Низкие остатки:")
    if low:
        lines.extend(
            f"- {short_name(item['name'])}: {item['quantity']} шт., {_stock_days_text(item)}"
            for item in low
        )
    else:
        lines.append("- критичных остатков нет")

    lines.append("")
    lines.append("Без продаж 30 дней:")
    if dead:
        lines.extend(f"- {short_name(item['name'])}: {item['quantity']} шт." for item in dead)
    else:
        lines.append("- проблемных товаров не найдено")

    lines.append("")
    if drop:
        lines.append(
            "Вывод: есть резкое падение продаж "
            f"на {drop['drop_percent']:.0f}% к предыдущим 7 дням."
        )
    elif week["quantity"] == 0:
        lines.append("Вывод: продаж за 7 дней нет, нужно проверить трафик, цены и наличие.")
    elif low:
        lines.append("Вывод: есть риск упущенных продаж из-за низких остатков.")
    else:
        lines.append("Вывод: критичных проблем по базовым метрикам не найдено.")

    report_text = "\n".join(lines)
    if include_ai:
        ai_text = await generate_ai_summary(report_text)
        if ai_text:
            report_text = f"{report_text}\n\nAI-сводка:\n{ai_text}"
    return report_text


def money(value: Decimal | float | int) -> str:
    amount = Decimal(str(value)).quantize(Decimal("1"))
    return f"{amount:,.0f} ₽".replace(",", " ")


def short_name(value: str | None, limit: int = 54) -> str:
    text = value or "Без названия"
    if len(text) <= limit:
        return text
    return f"{text[: limit - 1]}..."


def _product_stock_lines(items: list[dict]) -> list[str]:
    lines: list[str] = []
    for item in items:
        lines.append(f"- {short_name(item['name'])}: {item['quantity']} шт., {_stock_days_text(item)}")
    return lines


def _stock_days_text(item: dict) -> str:
    days = item.get("stock_days")
    if days is None:
        return "дней запаса: нет продаж"
    return f"дней запаса: ~{Decimal(str(days)).quantize(Decimal('1'))}"
