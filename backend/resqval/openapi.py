"""Exporta el esquema OpenAPI: `uv run python -m resqval.openapi > ../frontend/openapi.json`."""

from __future__ import annotations

import json
import sys

from resqval.api.app import create_app
from resqval.config import Settings


def main() -> None:
    settings = Settings(operator_token="solo-para-exportar-el-esquema", _env_file=None)
    schema = create_app(settings, maintenance=False).openapi()
    text = json.dumps(schema, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    # Bytes UTF-8 con LF: en Windows, stdout usaría la página de códigos local y CRLF.
    sys.stdout.buffer.write(text.encode("utf-8"))


if __name__ == "__main__":
    main()
