from __future__ import annotations

import hashlib
from datetime import datetime
from decimal import Decimal
from typing import Any

import httpx


class OzonClient:
    base_url = "https://api-seller.ozon.ru"

    def __init__(self, client_id: str, api_key: str, timeout: float = 30.0) -> None:
        self._headers = {
            "Client-Id": client_id,
            "Api-Key": api_key,
            "Content-Type": "application/json",
        }
        self._timeout = timeout

    async def _post(self, path: str, payload: dict[str, Any]) -> Any:
        async with httpx.AsyncClient(timeout=self._timeout) as client:
            response = await client.post(f"{self.base_url}{path}", headers=self._headers, json=payload)
            response.raise_for_status()
            return response.json()

    async def test_connection(self) -> bool:
        data = await self._post(
            "/v3/product/list",
            {"filter": {"visibility": "ALL"}, "limit": 1},
        )
        return "result" in data

    async def fetch_products(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        last_id = ""

        while True:
            data = await self._post(
                "/v3/product/list",
                {
                    "filter": {"visibility": "ALL"},
                    "last_id": last_id,
                    "limit": 1000,
                },
            )
            result = data.get("result", {})
            batch = result.get("items", []) or []
            product_ids = [item.get("product_id") for item in batch if item.get("product_id")]
            info_by_id = await self._fetch_product_info(product_ids)

            for item in batch:
                product_id = item.get("product_id")
                if not product_id:
                    continue
                info = info_by_id.get(int(product_id), {})
                items.append(
                    {
                        "external_product_id": str(product_id),
                        "sku": item.get("offer_id") or info.get("offer_id"),
                        "barcode": info.get("barcode"),
                        "name": info.get("name") or item.get("offer_id") or str(product_id),
                        "brand": info.get("brand"),
                        "category": info.get("category"),
                    }
                )

            last_id = result.get("last_id") or ""
            if not batch or not last_id:
                break

        return items

    async def _fetch_product_info(self, product_ids: list[int]) -> dict[int, dict[str, Any]]:
        if not product_ids:
            return {}
        data = await self._post("/v3/product/info/list", {"product_id": product_ids[:1000]})
        result: dict[int, dict[str, Any]] = {}
        for item in data.get("items", []) or []:
            product_id = item.get("id") or item.get("product_id")
            if product_id:
                result[int(product_id)] = item
        return result

    async def fetch_stocks(self) -> list[dict[str, Any]]:
        stocks: list[dict[str, Any]] = []
        last_id = ""

        while True:
            data = await self._post(
                "/v4/product/info/stocks",
                {
                    "filter": {"visibility": "ALL"},
                    "last_id": last_id,
                    "limit": 1000,
                },
            )
            result = data.get("result", {})
            batch = result.get("items", []) or []
            for item in batch:
                product_id = item.get("product_id")
                if not product_id:
                    continue
                stock_rows = item.get("stocks") or []
                if not stock_rows:
                    stocks.append(_stock_row(item, None))
                    continue
                for stock in stock_rows:
                    stocks.append(_stock_row(item, stock))

            last_id = result.get("last_id") or ""
            if not batch or not last_id:
                break

        return stocks

    async def fetch_sales(self, date_from: datetime, date_to: datetime) -> list[dict[str, Any]]:
        data = await self._post(
            "/v1/analytics/data",
            {
                "date_from": date_from.date().isoformat(),
                "date_to": date_to.date().isoformat(),
                "metrics": ["revenue", "ordered_units"],
                "dimension": ["sku", "day"],
                "filters": [],
                "sort": [{"key": "revenue", "order": "DESC"}],
                "limit": 1000,
                "offset": 0,
            },
        )
        rows = data.get("result", {}).get("data", []) or []
        sales: list[dict[str, Any]] = []
        for row in rows:
            dimensions = row.get("dimensions", []) or []
            metrics = row.get("metrics", []) or []
            sku = _dimension_value(dimensions, "sku")
            day = _dimension_value(dimensions, "day")
            if not sku or not day:
                continue
            sold_at = datetime.fromisoformat(str(day))
            quantity = int(float(metrics[1] if len(metrics) > 1 else 0))
            amount = Decimal(str(metrics[0] if metrics else 0))
            if quantity <= 0 and amount <= 0:
                continue
            sale_id = _stable_sale_id(sku, day, quantity, amount)
            sales.append(
                {
                    "external_sale_id": sale_id,
                    "external_product_id": str(sku),
                    "sku": str(sku),
                    "barcode": None,
                    "name": str(sku),
                    "brand": None,
                    "category": None,
                    "sold_at": sold_at,
                    "quantity": quantity,
                    "amount": amount,
                    "currency": "RUB",
                    "source_payload": row,
                }
            )
        return sales


def _stock_row(item: dict[str, Any], stock: dict[str, Any] | None) -> dict[str, Any]:
    stock = stock or {}
    product_id = item.get("product_id")
    return {
        "external_product_id": str(product_id),
        "sku": item.get("offer_id"),
        "barcode": None,
        "name": item.get("offer_id") or str(product_id),
        "brand": None,
        "category": None,
        "warehouse_name": stock.get("warehouse_name") or stock.get("type"),
        "quantity": int(stock.get("present") or stock.get("free_to_sell_amount") or 0),
    }


def _dimension_value(dimensions: list[dict[str, Any]], key: str) -> Any:
    for item in dimensions:
        if item.get("id") == key or item.get("name") == key:
            return item.get("value") or item.get("name")
    if key == "sku" and dimensions:
        return dimensions[0].get("id") or dimensions[0].get("name")
    if key == "day" and len(dimensions) > 1:
        return dimensions[1].get("id") or dimensions[1].get("name")
    return None


def _stable_sale_id(sku: str, day: str, quantity: int, amount: Decimal) -> str:
    raw = f"{sku}|{day}|{quantity}|{amount}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()

