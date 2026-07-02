from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    ApiCredential,
    Client,
    MarketplaceAccount,
    Subscription,
    UsageLog,
    User,
    utcnow,
)
from app.security import CredentialCipher


async def get_or_create_user(
    session: AsyncSession,
    telegram_user_id: int,
    username: str | None = None,
    first_name: str | None = None,
    last_name: str | None = None,
) -> User:
    user = await session.scalar(select(User).where(User.telegram_user_id == telegram_user_id))
    if user is None:
        user = User(
            telegram_user_id=telegram_user_id,
            username=username,
            first_name=first_name,
            last_name=last_name,
        )
        session.add(user)
        await session.flush()
        return user

    user.username = username
    user.first_name = first_name
    user.last_name = last_name
    return user


async def get_active_client_for_telegram(
    session: AsyncSession,
    telegram_user_id: int,
) -> Client | None:
    now = utcnow()
    statement = (
        select(Client)
        .join(Subscription, Subscription.client_id == Client.id)
        .where(
            Client.owner_telegram_user_id == telegram_user_id,
            Client.is_active.is_(True),
            Subscription.is_active.is_(True),
            Subscription.ends_at >= now,
        )
        .order_by(Subscription.ends_at.desc(), Client.id.asc())
    )
    return await session.scalar(statement)


async def has_active_subscription(session: AsyncSession, client_id: int) -> bool:
    now = utcnow()
    count = await session.scalar(
        select(func.count(Subscription.id)).where(
            Subscription.client_id == client_id,
            Subscription.is_active.is_(True),
            Subscription.ends_at >= now,
        )
    )
    return bool(count)


async def get_active_clients(session: AsyncSession) -> list[Client]:
    now = utcnow()
    statement = (
        select(Client)
        .join(Subscription, Subscription.client_id == Client.id)
        .where(
            Client.is_active.is_(True),
            Subscription.is_active.is_(True),
            Subscription.ends_at >= now,
        )
        .order_by(Client.id)
        .distinct()
    )
    return list((await session.scalars(statement)).all())


async def get_client_accounts(session: AsyncSession, client_id: int) -> list[MarketplaceAccount]:
    statement = select(MarketplaceAccount).where(
        MarketplaceAccount.client_id == client_id,
        MarketplaceAccount.is_active.is_(True),
    )
    return list((await session.scalars(statement)).all())


async def get_account_credentials(
    session: AsyncSession,
    marketplace_account_id: int,
) -> dict[str, str]:
    cipher = CredentialCipher()
    rows = (
        await session.scalars(
            select(ApiCredential).where(
                ApiCredential.marketplace_account_id == marketplace_account_id
            )
        )
    ).all()
    return {row.credential_name: cipher.decrypt(row.encrypted_value) for row in rows}


async def set_account_credentials(
    session: AsyncSession,
    marketplace_account: MarketplaceAccount,
    credentials: dict[str, str],
) -> None:
    cipher = CredentialCipher()
    for name, value in credentials.items():
        existing = await session.scalar(
            select(ApiCredential).where(
                and_(
                    ApiCredential.marketplace_account_id == marketplace_account.id,
                    ApiCredential.credential_name == name,
                )
            )
        )
        encrypted_value = cipher.encrypt(value)
        if existing is None:
            session.add(
                ApiCredential(
                    marketplace_account_id=marketplace_account.id,
                    credential_name=name,
                    encrypted_value=encrypted_value,
                )
            )
        else:
            existing.encrypted_value = encrypted_value


async def create_client_with_account(
    session: AsyncSession,
    *,
    name: str,
    owner_telegram_user_id: int,
    marketplace: str,
    account_name: str,
    credentials: dict[str, str],
    subscription_days: int,
) -> Client:
    user = await get_or_create_user(session, owner_telegram_user_id)
    client = Client(
        name=name,
        owner_user_id=user.id,
        owner_telegram_user_id=owner_telegram_user_id,
        is_active=True,
    )
    session.add(client)
    await session.flush()

    now = datetime.now(timezone.utc)
    session.add(
        Subscription(
            client_id=client.id,
            is_active=True,
            starts_at=now,
            ends_at=now + timedelta(days=subscription_days),
        )
    )
    account = MarketplaceAccount(
        client_id=client.id,
        marketplace=marketplace,
        name=account_name,
        is_active=True,
    )
    session.add(account)
    await session.flush()
    await set_account_credentials(session, account, credentials)
    return client


async def add_marketplace_account(
    session: AsyncSession,
    *,
    client_id: int,
    marketplace: str,
    account_name: str,
    credentials: dict[str, str],
) -> MarketplaceAccount:
    account = MarketplaceAccount(
        client_id=client_id,
        marketplace=marketplace,
        name=account_name,
        is_active=True,
    )
    session.add(account)
    await session.flush()
    await set_account_credentials(session, account, credentials)
    return account


async def extend_subscription(session: AsyncSession, client_id: int, days: int) -> Subscription:
    now = datetime.now(timezone.utc)
    subscription = await session.scalar(
        select(Subscription)
        .where(Subscription.client_id == client_id)
        .order_by(Subscription.ends_at.desc())
    )
    if subscription is None:
        subscription = Subscription(
            client_id=client_id,
            is_active=True,
            starts_at=now,
            ends_at=now + timedelta(days=days),
        )
        session.add(subscription)
    else:
        base_date = max(subscription.ends_at, now)
        subscription.ends_at = base_date + timedelta(days=days)
        subscription.is_active = True

    client = await session.get(Client, client_id)
    if client is not None:
        client.is_active = True
    return subscription


async def log_usage(
    session: AsyncSession,
    *,
    command: str,
    telegram_user_id: int | None,
    client_id: int | None = None,
    user_id: int | None = None,
) -> None:
    session.add(
        UsageLog(
            client_id=client_id,
            user_id=user_id,
            telegram_user_id=telegram_user_id,
            command=command,
        )
    )

