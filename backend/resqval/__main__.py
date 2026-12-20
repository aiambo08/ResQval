"""Arranque: `uv run resqval` o `python -m resqval`. Lee HOST/PORT de la configuración."""

from __future__ import annotations

import logging

import uvicorn

from resqval.api.app import create_app
from resqval.config import get_settings


def main() -> None:
    settings = get_settings()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s:     %(name)s: %(message)s")
    uvicorn.run(
        create_app(settings),
        host=settings.host,
        port=settings.port,
        proxy_headers=True,
        forwarded_allow_ips="*",
    )


if __name__ == "__main__":
    main()
