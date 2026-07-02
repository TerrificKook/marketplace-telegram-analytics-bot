from __future__ import annotations

from cryptography.fernet import Fernet, InvalidToken

from app.config import settings


def generate_encryption_key() -> str:
    return Fernet.generate_key().decode("ascii")


class CredentialCipher:
    def __init__(self, key: str | None = None) -> None:
        raw_key = key if key is not None else settings.credentials_encryption_key
        if not raw_key:
            raise RuntimeError(
                "CREDENTIALS_ENCRYPTION_KEY не задан. "
                "Создайте ключ командой: python -m app.cli generate_key"
            )
        self._fernet = Fernet(raw_key.encode("ascii"))

    def encrypt(self, value: str) -> str:
        return self._fernet.encrypt(value.encode("utf-8")).decode("ascii")

    def decrypt(self, encrypted_value: str) -> str:
        try:
            return self._fernet.decrypt(encrypted_value.encode("ascii")).decode("utf-8")
        except InvalidToken as exc:
            raise RuntimeError("Не удалось расшифровать API-ключ. Проверьте ключ шифрования.") from exc


def mask_secret(value: str | None) -> str:
    if not value:
        return ""
    if len(value) <= 8:
        return "***"
    return f"{value[:4]}...{value[-4:]}"

