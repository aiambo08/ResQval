"""Configuración tipada. Todas las variables llevan el prefijo RESQVAL_, salvo PORT (Railway)."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import AliasChoices, Field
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

    # Credencial de operador. Obligatoria fuera de desarrollo (se aplica en la fase 1).
    operator_token: str = ""

    # Telegram (fase 2).
    telegram_bot_token: str = ""
    telegram_webhook_secret: str = ""

    # Entorno: "development" o "production".
    env: str = "development"


@lru_cache
def get_settings() -> Settings:
    return Settings()
