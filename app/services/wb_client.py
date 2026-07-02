from __future__ import annotations

import asyncio
import base64
import json
import logging
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

import httpx


logger = logging.getLogger(__name__)

WBCategory = Literal["Content", "Analytics", "Marketplace", "Statistics"]

WB_TOKEN_CATEGORY_BITS: dict[WBCategory, int] = {
    "Content": 1,
    "Analytics": 2,
    "Marketplace": 4,
    "Statistics": 5,
}
WB_READ_ONLY_BIT = 30


@dataclass(frozen=True)
class WBEndpointSpec:
    task: str
    category: WBCategory
    method: Literal["GET", "POST"]
    url: str
    min_interval_seconds: float
    returns_task_id: bool = False


WB_ENDPOINTS: dict[str, WBEndpointSpec] = {
    "content_ping": WBEndpointSpec(
        task="content_ping",
        category="Content",
        method="GET",
        url="https://content-api.wildberries.ru/ping",
        min_interval_seconds=10.0,
    ),
    "analytics_ping": WBEndpointSpec(
        task="analytics_ping",
        category="Analytics",
        method="GET",
        url="https://seller-analytics-api.wildberries.ru/ping",
        min_interval_seconds=10.0,
    ),
    "marketplace_ping": WBEndpointSpec(
        task="marketplace_ping",
        category="Marketplace",
        method="GET",
        url="https://marketplace-api.wildberries.ru/ping",
        min_interval_seconds=10.0,
    ),
    "statistics_ping": WBEndpointSpec(
        task="statistics_ping",
        category="Statistics",
        method="GET",
        url="https://statistics-api.wildberries.ru/ping",
        min_interval_seconds=10.0,
    ),
    "product_cards": WBEndpointSpec(
        task="product_cards",
        category="Content",
        method="POST",
        url="https://content-api.wildberries.ru/content/v2/get/cards/list",
        min_interval_seconds=0.6,
    ),
    "wb_stocks": WBEndpointSpec(
        task="wb_stocks",
        category="Analytics",
        method="POST",
        url="https://seller-analytics-api.wildberries.ru/api/analytics/v1/stocks-report/wb-warehouses",
        min_interval_seconds=20.0,
    ),
    "fbs_stocks": WBEndpointSpec(
        task="fbs_stocks",
        category="Marketplace",
        method="POST",
        url="https://marketplace-api.wildberries.ru/api/v3/stocks/{warehouse_id}",
        min_interval_seconds=0.2,
    ),
    "sales": WBEndpointSpec(
        task="sales",
        category="Statistics",
        method="GET",
        url="https://statistics-api.wildberries.ru/api/v1/supplier/sales",
        min_interval_seconds=60.0,
    ),
    "warehouse_remains_create": WBEndpointSpec(
        task="warehouse_remains_create",
        category="Analytics",
        method="GET",
        url="https://seller-analytics-api.wildberries.ru/api/v1/warehouse_remains",
        min_interval_seconds=60.0,
        returns_task_id=True,
    ),
    "warehouse_remains_status": WBEndpointSpec(
        task="warehouse_remains_status",
        category="Analytics",
        method="GET",
        url="https://seller-analytics-api.wildberries.ru/api/v1/warehouse_remains/tasks/{task_id}/status",
        min_interval_seconds=5.0,
    ),
    "warehouse_remains_download": WBEndpointSpec(
        task="warehouse_remains_download",
        category="Analytics",
        method="GET",
        url="https://seller-analytics-api.wildberries.ru/api/v1/warehouse_remains/tasks/{task_id}/download",
        min_interval_seconds=60.0,
    ),
}


class WBAPIError(RuntimeError):
    def __init__(self, status_code: int, task: str, message: str) -> None:
        self.status_code = status_code
        self.task = task
        super().__init__(f"WB API error {status_code} for {task}: {message}")


class WBClient:
    def __init__(
        self,
        token: str,
        *,
        fbs_warehouse_ids: list[int] | None = None,
        timeout: float = 30.0,
    ) -> None:
        self._headers = {"Authorization": token}
        self._timeout = timeout
        self._token_payload = _decode_jwt_payload(token)
        self._fbs_warehouse_ids = fbs_warehouse_ids or []
        self._last_request_at: dict[str, float] = {}

    async def test_connection(self) -> bool:
        tasks = ["content_ping", "analytics_ping", "statistics_ping"]
        if self._fbs_warehouse_ids:
            tasks.append("marketplace_ping")
        for task in tasks:
            await self._request(WB_ENDPOINTS[task])
        return True

    async def fetch_products(self) -> list[dict[str, Any]]:
        products: list[dict[str, Any]] = []
        payload: dict[str, Any] = {
            "settings": {
                "sort": {"ascending": True},
                "cursor": {"limit": 100},
                "filter": {"withPhoto": -1},
            }
        }

        while True:
            data = await self._request(WB_ENDPOINTS["product_cards"], payload=payload)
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
                        "chrt_ids": _chrt_ids(card),
                        "name": card.get("title") or card.get("imtName") or "No name",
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
        wb_stocks = await self.fetch_wb_warehouse_stocks()
        if not self._fbs_warehouse_ids:
            return wb_stocks
        return wb_stocks + await self.fetch_fbs_stocks()

    async def fetch_wb_warehouse_stocks(self) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        limit = 250000
        offset = 0

        while True:
            data = await self._request(
                WB_ENDPOINTS["wb_stocks"],
                payload={"limit": limit, "offset": offset},
            )
            items = (data.get("data", {}) or {}).get("items", []) if isinstance(data, dict) else []
            for item in items:
                nm_id = item.get("nmId") or item.get("nmID")
                if nm_id is None:
                    continue
                result.append(
                    {
                        "external_product_id": str(nm_id),
                        "sku": str(item.get("chrtId") or ""),
                        "barcode": None,
                        "name": str(nm_id),
                        "brand": None,
                        "category": None,
                        "warehouse_name": item.get("warehouseName"),
                        "quantity": int(item.get("quantity") or 0),
                    }
                )

            if len(items) < limit:
                break
            offset += limit

        return result

    async def fetch_fbs_stocks(self) -> list[dict[str, Any]]:
        products = await self.fetch_products()
        chrt_to_product: dict[int, dict[str, Any]] = {}
        for product in products:
            for chrt_id in product.get("chrt_ids", []):
                chrt_to_product[int(chrt_id)] = product

        if not chrt_to_product:
            logger.info("WB FBS stocks skipped: no chrtIds found in product cards")
            return []

        rows: list[dict[str, Any]] = []
        chrt_ids = list(chrt_to_product)
        for warehouse_id in self._fbs_warehouse_ids:
            for chunk in _chunks(chrt_ids, 1000):
                data = await self._request(
                    WB_ENDPOINTS["fbs_stocks"],
                    path_params={"warehouse_id": warehouse_id},
                    payload={"chrtIds": chunk},
                )
                for stock in data.get("stocks", []) if isinstance(data, dict) else []:
                    chrt_id = stock.get("chrtId")
                    product = chrt_to_product.get(int(chrt_id)) if chrt_id is not None else None
                    if product is None:
                        continue
                    rows.append(
                        {
                            "external_product_id": product["external_product_id"],
                            "sku": product.get("sku"),
                            "barcode": product.get("barcode"),
                            "name": product.get("name"),
                            "brand": product.get("brand"),
                            "category": product.get("category"),
                            "warehouse_name": f"FBS warehouse {warehouse_id}",
                            "quantity": int(stock.get("amount") or 0),
                        }
                    )
        return rows

    async def fetch_sales(self, date_from: datetime, date_to: datetime) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        next_date_from = date_from.isoformat()

        while True:
            data = await self._request(
                WB_ENDPOINTS["sales"],
                params={"dateFrom": next_date_from, "flag": 0},
            )
            rows = data or []
            if not rows:
                break

            max_last_change: datetime | None = None
            for item in rows:
                sold_at = _parse_datetime(item.get("date") or item.get("lastChangeDate"))
                last_change = _parse_datetime(item.get("lastChangeDate"))
                if last_change and (max_last_change is None or last_change > max_last_change):
                    max_last_change = last_change
                if sold_at is None or sold_at > date_to:
                    continue
                nm_id = item.get("nmId") or item.get("nmID")
                if nm_id is None:
                    continue
                amount = item.get("forPay") or item.get("finishedPrice") or item.get("totalPrice") or 0
                result.append(
                    {
                        "external_sale_id": str(
                            item.get("saleID") or item.get("srid") or _fallback_id(item)
                        ),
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

            if len(rows) < 80000 or max_last_change is None:
                break
            next_date_from = max_last_change.isoformat()

        return result

    async def create_warehouse_remains_task(self, params: dict[str, Any]) -> str:
        data = await self._request(WB_ENDPOINTS["warehouse_remains_create"], params=params)
        task_id = (data.get("data", {}) or {}).get("taskId") if isinstance(data, dict) else None
        if not task_id:
            raise WBAPIError(200, "warehouse_remains_create", "WB response did not contain taskId")
        return str(task_id)

    async def wait_warehouse_remains_report(
        self,
        task_id: str,
        *,
        max_checks: int = 12,
    ) -> list[dict[str, Any]]:
        for _ in range(max_checks):
            status_data = await self._request(
                WB_ENDPOINTS["warehouse_remains_status"],
                path_params={"task_id": task_id},
            )
            status = ((status_data.get("data", {}) or {}).get("status") or "").lower()
            if status == "done":
                report = await self._request(
                    WB_ENDPOINTS["warehouse_remains_download"],
                    path_params={"task_id": task_id},
                )
                return report if isinstance(report, list) else []
            await asyncio.sleep(WB_ENDPOINTS["warehouse_remains_status"].min_interval_seconds)
        raise WBAPIError(429, "warehouse_remains_status", "Report is not ready yet; reuse taskId later")

    async def _request(
        self,
        spec: WBEndpointSpec,
        *,
        params: dict[str, Any] | None = None,
        payload: dict[str, Any] | None = None,
        path_params: dict[str, Any] | None = None,
        retry_count: int = 2,
    ) -> Any:
        self._validate_token_for_category(spec)
        await self._wait_for_endpoint(spec)
        url = _format_url(spec.url, path_params)

        async with httpx.AsyncClient(timeout=self._timeout) as client:
            for attempt in range(retry_count + 1):
                response = await client.request(
                    spec.method,
                    url,
                    headers=self._headers,
                    params=params,
                    json=payload,
                )
                if response.status_code == 429 and attempt < retry_count:
                    await asyncio.sleep(_retry_after_seconds(response, spec.min_interval_seconds))
                    continue
                if response.status_code >= 400:
                    raise _build_wb_error(response, spec)
                if response.status_code == 204:
                    return None
                return response.json()

        raise WBAPIError(429, spec.task, "Rate limit retry exhausted")

    async def _wait_for_endpoint(self, spec: WBEndpointSpec) -> None:
        now = asyncio.get_running_loop().time()
        last = self._last_request_at.get(spec.task)
        if last is not None:
            wait_seconds = spec.min_interval_seconds - (now - last)
            if wait_seconds > 0:
                await asyncio.sleep(wait_seconds)
        self._last_request_at[spec.task] = asyncio.get_running_loop().time()

    def _validate_token_for_category(self, spec: WBEndpointSpec) -> None:
        if not self._token_payload:
            raise WBAPIError(
                401,
                spec.task,
                "WB token is not a readable JWT. Create a WB token in seller cabinet.",
            )
        if not _token_has_category(self._token_payload, spec.category):
            raise WBAPIError(
                403,
                spec.task,
                f"WB token must include {spec.category} category for this task.",
            )
        if not _token_is_read_only(self._token_payload):
            logger.warning("WB token for task %s is not marked as read-only", spec.task)


def _decode_jwt_payload(token: str) -> dict[str, Any]:
    parts = token.split(".")
    if len(parts) < 2:
        return {}
    raw_payload = parts[1]
    padding = "=" * (-len(raw_payload) % 4)
    try:
        decoded = base64.urlsafe_b64decode(f"{raw_payload}{padding}")
        payload = json.loads(decoded.decode("utf-8"))
    except (ValueError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _token_has_category(payload: dict[str, Any], category: WBCategory) -> bool:
    bitmask = _safe_int(payload.get("s"))
    if bitmask is None:
        return False
    bit = WB_TOKEN_CATEGORY_BITS[category]
    return bool(bitmask & (1 << bit) or bitmask & (1 << (bit - 1)))


def _token_is_read_only(payload: dict[str, Any]) -> bool:
    bitmask = _safe_int(payload.get("s"))
    if bitmask is None:
        return False
    return bool(bitmask & (1 << WB_READ_ONLY_BIT) or bitmask & (1 << (WB_READ_ONLY_BIT - 1)))


def _build_wb_error(response: httpx.Response, spec: WBEndpointSpec) -> WBAPIError:
    status = response.status_code
    message_by_status = {
        401: "token is missing, expired, or invalid",
        403: "token category is wrong or access is denied",
        406: "token category is wrong or access is denied",
        404: "endpoint is wrong or task report is not ready",
        429: "too many requests; wait before retrying",
    }
    if status >= 500:
        message = "WB service error; retry later"
    else:
        message = message_by_status.get(status, "request rejected by WB")

    details = _response_detail(response)
    if details:
        message = f"{message}: {details}"
    return WBAPIError(status, spec.task, message[:1000])


def _response_detail(response: httpx.Response) -> str:
    try:
        data = response.json()
    except ValueError:
        return response.text[:300]
    if isinstance(data, dict):
        for key in ("detail", "title", "message", "statusText"):
            if data.get(key):
                return str(data[key])
    return ""


def _retry_after_seconds(response: httpx.Response, default: float) -> float:
    for header in ("X-Ratelimit-Retry", "Retry-After", "X-Ratelimit-Reset"):
        value = response.headers.get(header)
        seconds = _safe_float(value)
        if seconds is not None and seconds > 0:
            return min(seconds, 120.0)
    return min(max(default, 1.0), 120.0)


def _format_url(url: str, path_params: dict[str, Any] | None) -> str:
    if not path_params:
        return url
    return url.format(**path_params)


def _chunks(items: list[int], size: int) -> list[list[int]]:
    return [items[index : index + size] for index in range(0, len(items), size)]


def _safe_int(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _safe_float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _first_barcode(card: dict[str, Any]) -> str | None:
    sizes = card.get("sizes") or []
    for size in sizes:
        skus = size.get("skus") or []
        if skus:
            return str(skus[0])
    return None


def _chrt_ids(card: dict[str, Any]) -> list[int]:
    result: list[int] = []
    for size in card.get("sizes") or []:
        chrt_id = _safe_int(size.get("chrtID") or size.get("chrtId"))
        if chrt_id is not None:
            result.append(chrt_id)
    return result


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
