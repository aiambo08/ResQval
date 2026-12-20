"""Configuración tipada. Todas las variables llevan el prefijo RESQVAL_, salvo PORT (Railway)."""

from __future__ import annotations

import hashlib
import hmac
from functools import lru_cache
from pathlib import Path

from pydantic import AliasChoices, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="RESQVAL_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Servidor. PORT sin prefijo es la que inyecta Railway.
    host: str = "127.0.0.1"
    port: int = Field(default=8000, validation_alias=AliasChoices("PORT", "RESQVAL_PORT"))

    # Persistencia: ruta del fichero SQLite (en Railway, dentro del volumen: /data/resqval.sqlite).
    db_path: Path = Path("data/resqval.sqlite")

    # Carpeta con el build del frontend (frontend/dist). Si no existe, solo se sirve la API.
    static_dir: Path | None = None

    # Recinto: JSON con las zonas. Vacío = festival de ejemplo incluido en el paquete.
    festival_path: Path | None = None

    # Operadores de la sala: "Nombre:rol:token" separados por ";" (rol: operador | director).
    # Atajo: RESQVAL_OPERATOR_TOKEN crea un único operador «Operador» con rol director.
    # En desarrollo, sin ninguno, se genera un token temporal y se muestra en el log.
    operators: str = ""
    operator_token: str = ""
    session_hours: int = 12

    # Telegram. Sin token, el bot está desactivado y la sala funciona igual (modo manual).
    telegram_bot_token: str = ""

    # URL pública del servicio (https://…). Con ella, Telegram entrega por webhook;
    # sin ella (desarrollo local), el backend consulta a Telegram por long polling.
    public_url: str = ""

    # Entorno: "development" o "production".
    env: str = "development"

    @field_validator("festival_path", "static_dir", mode="before")
    @classmethod
    def empty_is_none(cls, value: object) -> object:
        """Una variable vacía (como en .env.example) significa «sin valor», no «carpeta actual»."""
        return None if isinstance(value, str) and not value.strip() else value

    @field_validator("public_url")
    @classmethod
    def clean_url(cls, value: str) -> str:
        value = value.strip().rstrip("/")
        if value and not value.startswith("https://"):
            raise ValueError("RESQVAL_PUBLIC_URL debe empezar por https:// (lo exige Telegram).")
        return value

    @property
    def telegram_enabled(self) -> bool:
        return bool(self.telegram_bot_token.strip())

    @property
    def telegram_webhook_secret(self) -> str:
        """Secreto del webhook, derivado del token del bot (una variable menos que gestionar)."""
        digest = hmac.new(
            self.telegram_bot_token.encode(), b"resqval-telegram-webhook", hashlib.sha256
        )
        return digest.hexdigest()


@lru_cache
def get_settings() -> Settings:
    return Settings()
