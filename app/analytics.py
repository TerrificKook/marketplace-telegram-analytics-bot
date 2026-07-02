from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models import Product, Sale, StockSnapshot


async def get_sales_summary(
    session: AsyncSession,
    client_id: int,
    date_from: datetime,
    date_to: datetime,
) -> dict[str, Any]:
    row = (
        await session.execute(
            select(
                func.coalesce(func.sum(Sale.amount), 0),
                func.coalesce(func.sum(Sale.quantity), 0),
                func.count(Sale.id),
            ).where(
                Sale.client_id == client_id,
                Sale.sold_at >= date_from,
                Sale.sold_at < date_to,
            )
        )
    ).one()
    days = max((date_to - date_from).total_seconds() / 86400, 1)
    revenue = Decimal(str(row[0] or 0))
    quantity = int(row[1] or 0)
    return {
        "revenue": revenue,
        "quantity": quantity,
        "sales_count": int(row[2] or 0),
        "avg_revenue_per_day": revenue / Decimal(str(days)),
        "avg_quantity_per_day": Decimal(quantity) / Decimal(str(days)),
    }


async def get_top_products(
    session: AsyncSession,
    client_id: int,
    date_from: datetime,
    date_to: datetime,
    limit: int = 10,
) -> list[dict[str, Any]]:
    rows = await session.execute(
        select(
            Product.id,
            Product.name,
            Product.sku,
            func.coalesce(func.sum(Sale.quantity), 0).label("quantity"),
            func.coalesce(func.sum(Sale.amount), 0).label("revenue"),
        )
        .join(Product, Product.id == Sale.product_id)
        .where(
            Sale.client_id == client_id,
            Sale.sold_at >= date_from,
            Sale.sold_at < date_to,
        )
        .group_by(Product.id, Product.name, Product.sku)
        .order_by(func.coalesce(func.sum(Sale.amount), 0).desc())
        .limit(limit)
    )
    return [
        {
            "product_id": row.id,
            "name": row.name,
            "sku": row.sku,
            "quantity": int(row.quantity or 0),
            "revenue": Decimal(str(row.revenue or 0)),
        }
        for row in rows
    ]


async def get_latest_stocks(
    session: AsyncSession,
    client_id: int,
    limit: int | None = None,
) -> list[dict[str, Any]]:
    latest = (
        select(
            StockSnapshot.product_id,
            StockSnapshot.warehouse_name,
            func.max(StockSnapshot.captured_at).label("captured_at"),
        )
        .where(StockSnapshot.client_id == client_id)
        .group_by(StockSnapshot.product_id, StockSnapshot.warehouse_name)
        .subquery()
    )
    statement = (
        select(
            Product.id,
            Product.name,
            Product.sku,
            func.coalesce(func.sum(StockSnapshot.quantity), 0).label("quantity"),
            func.max(StockSnapshot.captured_at).label("captured_at"),
        )
        .join(StockSnapshot, StockSnapshot.product_id == Product.id)
        .join(
            latest,
            and_(
                latest.c.product_id == StockSnapshot.product_id,
                latest.c.warehouse_name.is_not_distinct_from(StockSnapshot.warehouse_name),
                latest.c.captured_at == StockSnapshot.captured_at,
            ),
        )
        .where(Product.client_id == client_id)
        .group_by(Product.id, Product.name, Product.sku)
        .order_by(func.coalesce(func.sum(StockSnapshot.quantity), 0).asc(), Product.name.asc())
    )
    if limit:
        statement = statement.limit(limit)
    rows = await session.execute(statement)
    items = [
        {
            "product_id": row.id,
            "name": row.name,
            "sku": row.sku,
            "quantity": int(row.quantity or 0),
            "captured_at": row.captured_at,
        }
        for row in rows
    ]
    avg_sales = await get_average_daily_sales_by_product(session, client_id)
    for item in items:
        avg_daily = avg_sales.get(item["product_id"], Decimal("0"))
        item["avg_daily_sales"] = avg_daily
        item["stock_days"] = (
            Decimal(item["quantity"]) / avg_daily
            if avg_daily > 0
            else None
        )
    return items


async def get_average_daily_sales_by_product(
    session: AsyncSession,
    client_id: int,
    days: int = 30,
) -> dict[int, Decimal]:
    date_to = datetime.now(tz=stocks_timezone())
    date_from = date_to - timedelta(days=days)
    rows = await session.execute(
        select(
            Sale.product_id,
            func.coalesce(func.sum(Sale.quantity), 0).label("quantity"),
        )
        .where(
            Sale.client_id == client_id,
            Sale.product_id.is_not(None),
            Sale.sold_at >= date_from,
            Sale.sold_at < date_to,
        )
        .group_by(Sale.product_id)
    )
    return {
        int(row.product_id): Decimal(str(row.quantity or 0)) / Decimal(days)
        for row in rows
    }


async def get_low_stock_products(
    session: AsyncSession,
    client_id: int,
    threshold: int | None = None,
    limit: int = 20,
) -> list[dict[str, Any]]:
    threshold = settings.low_stock_threshold if threshold is None else threshold
    stocks = await get_latest_stocks(session, client_id)
    return [
        item
        for item in stocks
        if 0 < int(item["quantity"]) <= threshold
    ][:limit]


async def get_dead_products(
    session: AsyncSession,
    client_id: int,
    days_without_sales: int = 30,
    limit: int = 20,
) -> list[dict[str, Any]]:
    cutoff = datetime.now(tz=stocks_timezone()) - timedelta(days=days_without_sales)
    last_sales = (
        select(Sale.product_id, func.max(Sale.sold_at).label("last_sold_at"))
        .where(Sale.client_id == client_id)
        .group_by(Sale.product_id)
        .subquery()
    )
    rows = await session.execute(
        select(Product, last_sales.c.last_sold_at)
        .outerjoin(last_sales, last_sales.c.product_id == Product.id)
        .where(Product.client_id == client_id)
        .order_by(Product.name.asc())
    )
    stock_by_product = {
        item["product_id"]: item["quantity"]
        for item in await get_latest_stocks(session, client_id)
    }

    result: list[dict[str, Any]] = []
    for product, last_sold_at in rows:
        if last_sold_at and last_sold_at >= cutoff:
            continue
        stock = int(stock_by_product.get(product.id, 0))
        if stock <= 0:
            continue
        result.append(
            {
                "product_id": product.id,
                "name": product.name,
                "sku": product.sku,
                "quantity": stock,
                "last_sold_at": last_sold_at,
            }
        )
        if len(result) >= limit:
            break
    return result


async def detect_sales_drop(
    session: AsyncSession,
    client_id: int,
    percent: int | None = None,
) -> dict[str, Any] | None:
    percent = settings.sales_drop_percent if percent is None else percent
    now = datetime.now(tz=stocks_timezone())
    current_from = now - timedelta(days=7)
    previous_from = now - timedelta(days=14)
    current = await get_sales_summary(session, client_id, current_from, now)
    previous = await get_sales_summary(session, client_id, previous_from, current_from)
    previous_revenue = previous["revenue"]
    current_revenue = current["revenue"]
    if previous_revenue <= 0:
        return None
    drop = (previous_revenue - current_revenue) / previous_revenue * Decimal("100")
    if drop >= Decimal(percent):
        return {
            "drop_percent": drop,
            "current_revenue": current_revenue,
            "previous_revenue": previous_revenue,
        }
    return None


def stocks_timezone():
    from datetime import timezone

    return timezone.utc
