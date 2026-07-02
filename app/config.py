from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache

from dotenv import load_dotenv


load_dotenv()


def _get_bool(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _get_int(name: str, default: int) -> int:
    value = os.getenv(name)
    if value is None or value.strip() == "":
        return default
    return int(value)


def _get_int_list(name: str) -> set[int]:
    value = os.getenv(name, "")
    result: set[int] = set()
    for item in value.replace(";", ",").split(","):
        item = item.strip()
        if item:
            result.add(int(item))
    return result


def normalize_database_url(url: str) -> str:
    if url.startswith("postgresql://"):
        return url.replace("postgresql://", "postgresql+asyncpg://", 1)
    return url


@dataclass(frozen=True)
class Settings:
    app_name: str
    environment: str
    database_url: str
    bot_token: str
    admin_telegram_ids: set[int]
    credentials_encryption_key: str
    app_timezone: str
    low_stock_threshold: int
    sales_drop_percent: int
    daily_report_hour: int
    daily_report_minute: int
    port: int
    sql_echo: bool
    proxyapi_key: str
    proxyapi_url: str
    proxyapi_model: str


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings(
        app_name=os.getenv("APP_NAME", "TG Seller Analytics Bot"),
        environment=os.getenv("ENVIRONMENT", "local"),
        database_url=normalize_database_url(
            os.getenv(
                "DATABASE_URL",
                "postgresql+asyncpg://postgres:postgres@localhost:5432/tg_seller_bot",
            )
        ),
        bot_token=os.getenv("BOT_TOKEN", ""),
        admin_telegram_ids=_get_int_list("ADMIN_TELEGRAM_IDS"),
        credentials_encryption_key=os.getenv("CREDENTIALS_ENCRYPTION_KEY", ""),
        app_timezone=os.getenv("APP_TIMEZONE", "Europe/Moscow"),
        low_stock_threshold=_get_int("LOW_STOCK_THRESHOLD", 5),
        sales_drop_percent=_get_int("SALES_DROP_PERCENT", 40),
        daily_report_hour=_get_int("DAILY_REPORT_HOUR", 9),
        daily_report_minute=_get_int("DAILY_REPORT_MINUTE", 0),
        port=_get_int("PORT", 8000),
        sql_echo=_get_bool("SQL_ECHO", False),
        proxyapi_key=os.getenv("PROXYAPI_KEY", ""),
        proxyapi_url=os.getenv(
            "PROXYAPI_URL",
            "https://api.proxyapi.ru/openai/v1/chat/completions",
        ),
        proxyapi_model=os.getenv("PROXYAPI_MODEL", "gpt-4o-mini"),
    )


settings = get_settings()

