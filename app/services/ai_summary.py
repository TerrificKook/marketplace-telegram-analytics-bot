from __future__ import annotations

import logging

import httpx

from app.config import settings


logger = logging.getLogger(__name__)


async def generate_ai_summary(report_text: str) -> str | None:
    if not settings.proxyapi_key:
        return None

    payload = {
        "model": settings.proxyapi_model,
        "messages": [
            {
                "role": "system",
                "content": (
                    "Ты аналитик маркетплейсов. Дай короткий деловой вывод "
                    "на русском языке: что хорошо, что требует внимания, что сделать завтра."
                ),
            },
            {"role": "user", "content": report_text[:6000]},
        ],
        "temperature": 0.2,
    }
    headers = {
        "Authorization": f"Bearer {settings.proxyapi_key}",
        "Content-Type": "application/json",
    }
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            response = await client.post(settings.proxyapi_url, headers=headers, json=payload)
            response.raise_for_status()
            data = response.json()
        return data["choices"][0]["message"]["content"].strip()
    except Exception as exc:
        logger.warning("AI summary skipped: %s", exc)
        return None

