from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

import httpx


class WBClient:
    common_base_url = "https://common-api.wildberries.ru"
    content_base_url = "https://content-api.wildberries.ru"
    statistics_base_url = "https://statistics-api.wildberries.ru"

    def __init__(self, token: str, timeout: float = 30.0) -> None:
        self._headers = {"Authorization": token}
        self._timeout = timeout

    async def _get(self, url: str, params: dict[str, Any] | None = None) -> Any:
        async with httpx.AsyncClient(timeout=self._timeout) as client:
            response = await client.get(url, headers=self._headers, params=params)
            response.raise_for_status()
            if response.status_code == 204:
                return None
            return response.json()

    async def _post(self, url: str, payload: dict[str, Any]) -> Any:
        async with httpx.AsyncClient(timeout=self._timeout) as client:
            response = await client.post(url, headers=self._headers, json=payload)
            response.raise_for_status()
            if response.status_code == 204:
                return None
            return response.json()

    async def test_connection(self) -> bool:
        data = await self._get(f"{self.common_base_url}/ping")
        return data is not None

    async def fetch_products(self) -> list[dict[str, Any]]:
        products: list[dict[str, Any]] = []
        payload: dict[str, Any] = {
            "settings": {
                "cursor": {"limit": 100},
                "filter": {"withPhoto": -1},
            }
        }

        while True:
            data = await self._post(f"{self.content_base_url}/content/v2/get/cards/list", payload)
            cards = data.get("cards", []) if isinstance(data, dict) else []
            for card in cards:
                nm_id = card.get("nmID")
                if nm_id is None:
                    continue
                products.append(
                    {
                        "external_product_id": str(nm_id),
                        "sku": card.get("vendorCode"),
                        "barcode": _first_barcode(card),
                        "name": card.get("title") or card.get("imtName") or "Без названия",
                        "brand": card.get("brand"),
                        "category": card.get("subjectName"),
                    }
                )

            cursor = data.get("cursor", {}) if isinstance(data, dict) else {}
            if not cards or int(cursor.get("total", 0) or 0) < 100:
                break

            updated_at = cursor.get("updatedAt")
            nm_id = cursor.get("nmID")
            if not updated_at or not nm_id:
                break
            payload["settings"]["cursor"] = {
                "limit": 100,
                "updatedAt": updated_at,
                "nmID": nm_id,
            }

        return products

    async def fetch_stocks(self) -> list[dict[str, Any]]:
        date_from = (date.today() - timedelta(days=1)).isoformat()
        data = await self._get(
            f"{self.statistics_base_url}/api/v1/supplier/stocks",
            params={"dateFrom": date_from},
        )
        result: list[dict[str, Any]] = []
        for item in data or []:
            nm_id = item.get("nmId") or item.get("nmID") or item.get("subject")
            if nm_id is None:
                continue
            result.append(
                {
                    "external_product_id": str(nm_id),
                    "sku": item.get("supplierArticle"),
                    "barcode": item.get("barcode"),
                    "name": item.get("supplierArticle") or str(nm_id),
                    "brand": item.get("brand"),
                    "category": item.get("subject"),
                    "warehouse_name": item.get("warehouseName"),
                    "quantity": int(item.get("quantity") or 0),
                }
            )
        return result

    async def fetch_sales(self, date_from: datetime, date_to: datetime) -> list[dict[str, Any]]:
        data = await self._get(
            f"{self.statistics_base_url}/api/v1/supplier/sales",
            params={"dateFrom": date_from.isoformat(), "flag": 0},
        )
        result: list[dict[str, Any]] = []
        for item in data or []:
            sold_at = _parse_datetime(item.get("date") or item.get("lastChangeDate"))
            if sold_at is None or sold_at > date_to:
                continue
            nm_id = item.get("nmId") or item.get("nmID")
            if nm_id is None:
                continue
            amount = item.get("forPay") or item.get("finishedPrice") or item.get("totalPrice") or 0
            result.append(
                {
                    "external_sale_id": str(item.get("saleID") or item.get("srid") or _fallback_id(item)),
                    "external_product_id": str(nm_id),
                    "sku": item.get("supplierArticle"),
                    "barcode": item.get("barcode"),
                    "name": item.get("supplierArticle") or str(nm_id),
                    "brand": item.get("brand"),
                    "category": item.get("category") or item.get("subject"),
                    "sold_at": sold_at,
                    "quantity": int(item.get("quantity") or 1),
                    "amount": Decimal(str(amount)),
                    "currency": "RUB",
                    "source_payload": item,
                }
            )
        return result


def _first_barcode(card: dict[str, Any]) -> str | None:
    sizes = card.get("sizes") or []
    for size in sizes:
        skus = size.get("skus") or []
        if skus:
            return str(skus[0])
    return None


def _parse_datetime(value: Any) -> datetime | None:
    if not value:
        return None
    text = str(value).replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


def _fallback_id(item: dict[str, Any]) -> str:
    return "|".join(
        str(item.get(key) or "")
        for key in ("date", "lastChangeDate", "nmId", "supplierArticle", "forPay")
    )

