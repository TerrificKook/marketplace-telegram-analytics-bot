from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import MarketplaceAccount, Product, Sale, StockSnapshot, SyncLog, utcnow
from app.repositories import get_account_credentials, get_active_clients, get_client_accounts
from app.services.ozon_client import OzonClient
from app.services.wb_client import WBClient


logger = logging.getLogger(__name__)


async def sync_all_clients(session: AsyncSession, days: int = 31) -> dict[str, int]:
    clients = await get_active_clients(session)
    totals = {"clients": len(clients), "accounts": 0, "errors": 0}
    for client in clients:
        accounts = await get_client_accounts(session, client.id)
        for account in accounts:
            totals["accounts"] += 1
            try:
                await sync_marketplace_account(session, account, days=days)
                await session.commit()
            except Exception as exc:
                await session.rollback()
                totals["errors"] += 1
                logger.exception("Sync failed for account %s: %s", account.id, exc)
    return totals


async def sync_marketplace_account(
    session: AsyncSession,
    account: MarketplaceAccount,
    days: int = 31,
) -> None:
    log = SyncLog(
        client_id=account.client_id,
        marketplace_account_id=account.id,
        sync_type="full",
        status="started",
    )
    session.add(log)
    await session.flush()

    try:
        client = await _build_client(session, account)
        date_to = datetime.now(timezone.utc)
        date_from = date_to - timedelta(days=days)

        products = await client.fetch_products()
        for product_data in products:
            await upsert_product(session, account, product_data)

        stock_rows = await client.fetch_stocks()
        for stock_data in stock_rows:
            product = await upsert_product(session, account, stock_data)
            session.add(
                StockSnapshot(
                    client_id=account.client_id,
                    marketplace_account_id=account.id,
                    product_id=product.id,
                    warehouse_name=stock_data.get("warehouse_name"),
                    quantity=int(stock_data.get("quantity") or 0),
                    captured_at=utcnow(),
                )
            )

        sales_rows = await client.fetch_sales(date_from, date_to)
        for sale_data in sales_rows:
            product = await upsert_product(session, account, sale_data)
            await insert_sale_if_new(session, account, product, sale_data)

        log.status = "success"
        log.message = (
            f"products={len(products)}, stocks={len(stock_rows)}, sales={len(sales_rows)}"
        )
    except Exception as exc:
        log.status = "error"
        log.message = str(exc)[:1000]
        raise
    finally:
        log.finished_at = utcnow()


async def _build_client(session: AsyncSession, account: MarketplaceAccount) -> WBClient | OzonClient:
    credentials = await get_account_credentials(session, account.id)
    if account.marketplace == "wb":
        token = credentials.get("wb_token")
        if not token:
            raise RuntimeError("Для WB-аккаунта не задан wb_token.")
        return WBClient(
            token=token,
            fbs_warehouse_ids=_parse_id_list(credentials.get("wb_fbs_warehouse_ids")),
        )
    if account.marketplace == "ozon":
        client_id = credentials.get("ozon_client_id")
        api_key = credentials.get("ozon_api_key")
        if not client_id or not api_key:
            raise RuntimeError("Для Ozon-аккаунта не заданы ozon_client_id/ozon_api_key.")
        return OzonClient(client_id=client_id, api_key=api_key)
    raise RuntimeError(f"Неизвестный маркетплейс: {account.marketplace}")


def _parse_id_list(value: str | None) -> list[int]:
    if not value:
        return []
    result: list[int] = []
    for item in value.replace(";", ",").split(","):
        item = item.strip()
        if not item:
            continue
        result.append(int(item))
    return result


async def upsert_product(
    session: AsyncSession,
    account: MarketplaceAccount,
    data: dict[str, Any],
) -> Product:
    external_id = str(data.get("external_product_id") or data.get("sku") or data.get("barcode"))
    product = await session.scalar(
        select(Product).where(
            Product.marketplace_account_id == account.id,
            Product.external_product_id == external_id,
        )
    )
    if product is None:
        product = Product(
            client_id=account.client_id,
            marketplace_account_id=account.id,
            external_product_id=external_id,
            sku=data.get("sku"),
            barcode=data.get("barcode"),
            name=data.get("name") or "Без названия",
            brand=data.get("brand"),
            category=data.get("category"),
        )
        session.add(product)
        await session.flush()
        return product

    product.sku = data.get("sku") or product.sku
    product.barcode = data.get("barcode") or product.barcode
    product.name = data.get("name") or product.name
    product.brand = data.get("brand") or product.brand
    product.category = data.get("category") or product.category
    return product


async def insert_sale_if_new(
    session: AsyncSession,
    account: MarketplaceAccount,
    product: Product,
    data: dict[str, Any],
) -> None:
    external_sale_id = str(data["external_sale_id"])
    existing = await session.scalar(
        select(Sale.id).where(
            Sale.marketplace_account_id == account.id,
            Sale.external_sale_id == external_sale_id,
        )
    )
    if existing:
        return

    amount = data.get("amount") or Decimal("0")
    if not isinstance(amount, Decimal):
        amount = Decimal(str(amount))
    session.add(
        Sale(
            client_id=account.client_id,
            marketplace_account_id=account.id,
            product_id=product.id,
            external_sale_id=external_sale_id,
            sold_at=data["sold_at"],
            quantity=int(data.get("quantity") or 1),
            amount=amount,
            currency=data.get("currency") or "RUB",
            source_payload=data.get("source_payload"),
        )
    )
