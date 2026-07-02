from __future__ import annotations

import argparse
import asyncio
from typing import Any

from app.db import session_scope
from app.logging_config import setup_logging
from app.repositories import add_marketplace_account, create_client_with_account, extend_subscription
from app.security import generate_encryption_key
from app.tasks import (
    check_low_stock_alerts,
    check_subscriptions,
    send_daily_reports,
    sync_all_clients,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="TG Seller Analytics Bot commands")
    subparsers = parser.add_subparsers(dest="command", required=True)

    subparsers.add_parser("generate_key", help="создать ключ шифрования для .env")

    create_client = subparsers.add_parser("create_client", help="добавить первого клиента")
    create_client.add_argument("--name", required=True)
    create_client.add_argument("--telegram-user-id", required=True, type=int)
    create_client.add_argument("--marketplace", required=True, choices=["wb", "ozon"])
    create_client.add_argument("--account-name", default="Основной аккаунт")
    create_client.add_argument("--subscription-days", type=int, default=30)
    create_client.add_argument("--wb-token")
    create_client.add_argument(
        "--wb-fbs-warehouse-ids",
        help="Optional WB FBS warehouse IDs, comma-separated",
    )
    create_client.add_argument("--ozon-client-id")
    create_client.add_argument("--ozon-api-key")

    add_account = subparsers.add_parser("add_account", help="добавить маркетплейс-аккаунт клиенту")
    add_account.add_argument("--client-id", required=True, type=int)
    add_account.add_argument("--marketplace", required=True, choices=["wb", "ozon"])
    add_account.add_argument("--account-name", default="Дополнительный аккаунт")
    add_account.add_argument("--wb-token")
    add_account.add_argument(
        "--wb-fbs-warehouse-ids",
        help="Optional WB FBS warehouse IDs, comma-separated",
    )
    add_account.add_argument("--ozon-client-id")
    add_account.add_argument("--ozon-api-key")

    extend = subparsers.add_parser("extend_subscription", help="продлить подписку клиента")
    extend.add_argument("--client-id", required=True, type=int)
    extend.add_argument("--days", required=True, type=int)

    subparsers.add_parser("sync_all_clients")
    subparsers.add_parser("send_daily_reports")
    subparsers.add_parser("check_low_stock_alerts")
    subparsers.add_parser("check_subscriptions")
    subparsers.add_parser("run_scheduler")
    return parser


async def run_command(args: argparse.Namespace) -> None:
    if args.command == "generate_key":
        print(generate_encryption_key())
        return
    if args.command == "create_client":
        credentials = _credentials_from_args(args)
        async with session_scope() as session:
            client = await create_client_with_account(
                session,
                name=args.name,
                owner_telegram_user_id=args.telegram_user_id,
                marketplace=args.marketplace,
                account_name=args.account_name,
                credentials=credentials,
                subscription_days=args.subscription_days,
            )
            await session.flush()
            print(f"Клиент создан: id={client.id}, name={client.name}")
        return
    if args.command == "add_account":
        credentials = _credentials_from_args(args)
        async with session_scope() as session:
            account = await add_marketplace_account(
                session,
                client_id=args.client_id,
                marketplace=args.marketplace,
                account_name=args.account_name,
                credentials=credentials,
            )
            await session.flush()
            print(f"Аккаунт добавлен: id={account.id}, marketplace={account.marketplace}")
        return
    if args.command == "extend_subscription":
        async with session_scope() as session:
            subscription = await extend_subscription(session, args.client_id, args.days)
            await session.flush()
            print(f"Подписка продлена до {subscription.ends_at.date().isoformat()}")
        return
    if args.command == "sync_all_clients":
        print(await sync_all_clients())
        return
    if args.command == "send_daily_reports":
        print(await send_daily_reports())
        return
    if args.command == "check_low_stock_alerts":
        print(await check_low_stock_alerts())
        return
    if args.command == "check_subscriptions":
        print(await check_subscriptions())
        return
    if args.command == "run_scheduler":
        from app.scheduler import run_scheduler

        await run_scheduler()
        return
    raise RuntimeError(f"Неизвестная команда: {args.command}")


def _credentials_from_args(args: argparse.Namespace) -> dict[str, str]:
    if args.marketplace == "wb":
        if not args.wb_token:
            raise SystemExit("Для WB нужен --wb-token")
        credentials = {"wb_token": args.wb_token}
        if args.wb_fbs_warehouse_ids:
            credentials["wb_fbs_warehouse_ids"] = args.wb_fbs_warehouse_ids
        return credentials
    if args.marketplace == "ozon":
        if not args.ozon_client_id or not args.ozon_api_key:
            raise SystemExit("Для Ozon нужны --ozon-client-id и --ozon-api-key")
        return {
            "ozon_client_id": args.ozon_client_id,
            "ozon_api_key": args.ozon_api_key,
        }
    raise SystemExit("Неизвестный маркетплейс")


def main(argv: list[str] | None = None) -> None:
    setup_logging()
    parser = build_parser()
    args = parser.parse_args(argv)
    asyncio.run(run_command(args))


if __name__ == "__main__":
    main()
