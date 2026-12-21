"""Cliente mínimo de la Bot API de Telegram (httpx2, asíncrono) y canal de entrega.

Solo usa los métodos que necesita ResQval. El token del bot nunca aparece en logs ni errores.
"""

from __future__ import annotations

import logging
from typing import Any

import httpx2

from resqval.channels import DeliveryError, Message, MessageGone

log = logging.getLogger("resqval.telegram")
# httpx2 registra cada URL a nivel INFO, y la URL de la Bot API contiene el token.
logging.getLogger("httpx2").setLevel(logging.WARNING)
logging.getLogger("httpx").setLevel(logging.WARNING)

API_BASE = "https://api.telegram.org"
POLL_TIMEOUT_SECONDS = 25
# edited_message: así llega cada movimiento de una ubicación en directo.
ALLOWED_UPDATES = ["message", "edited_message", "callback_query"]


class TelegramError(DeliveryError):
    def __init__(
        self,
        description: str,
        *,
        code: int | None = None,
        permanent: bool = False,
        retry_after: float | None = None,
    ) -> None:
        super().__init__(description, permanent=permanent, retry_after=retry_after)
        self.code = code
        self.description = description


class TelegramClient:
    def __init__(
        self,
        token: str,
        *,
        base_url: str = API_BASE,
        transport: httpx2.AsyncBaseTransport | None = None,
    ) -> None:
        self._token = token
        self._http = httpx2.AsyncClient(
            base_url=f"{base_url}/bot{token}/",
            timeout=httpx2.Timeout(15.0),
            transport=transport,
        )

    async def close(self) -> None:
        await self._http.aclose()

    async def call(self, method: str, **params: Any) -> Any:
        body = {k: v for k, v in params.items() if v is not None}
        try:
            response = await self._http.post(method, json=body)
        except httpx2.HTTPError as exc:
            raise TelegramError(self._clean(f"{type(exc).__name__}: {exc}")) from None
        try:
            data = response.json()
        except ValueError:
            data = {}
        if response.status_code == 200 and data.get("ok"):
            return data.get("result")
        code = int(data.get("error_code") or response.status_code)
        description = self._clean(str(data.get("description") or f"HTTP {response.status_code}"))
        retry_after = (data.get("parameters") or {}).get("retry_after")
        if code == 429:
            raise TelegramError(description, code=code, retry_after=float(retry_after or 5))
        # 400 (petición incorrecta), 401 (token), 403 (bot bloqueado) y 404 no mejoran reintentando.
        permanent = code in (400, 401, 403, 404)
        raise TelegramError(description, code=code, permanent=permanent)

    def _clean(self, text: str) -> str:
        return text.replace(self._token, "<token>") if self._token else text

    # ------------------------------------------------------------------ métodos

    async def get_me(self) -> dict[str, Any]:
        return await self.call("getMe")

    async def set_webhook(self, url: str, secret: str) -> None:
        await self.call(
            "setWebhook",
            url=url,
            secret_token=secret,
            allowed_updates=ALLOWED_UPDATES,
            drop_pending_updates=False,
        )

    async def get_webhook_info(self) -> dict[str, Any]:
        info = await self.call("getWebhookInfo")
        return info if isinstance(info, dict) else {}

    async def delete_webhook(self) -> None:
        await self.call("deleteWebhook", drop_pending_updates=False)

    async def get_updates(self, offset: int | None) -> list[dict[str, Any]]:
        # Espera larga: Telegram retiene la petición hasta POLL_TIMEOUT_SECONDS si no hay nada.
        body = {
            "offset": offset,
            "timeout": POLL_TIMEOUT_SECONDS,
            "allowed_updates": ALLOWED_UPDATES,
        }
        try:
            response = await self._http.post(
                "getUpdates",
                json={k: v for k, v in body.items() if v is not None},
                timeout=POLL_TIMEOUT_SECONDS + 10,
            )
        except httpx2.HTTPError as exc:
            raise TelegramError(self._clean(f"{type(exc).__name__}: {exc}")) from None
        try:
            data = response.json()
        except ValueError:
            data = {}
        if response.status_code == 200 and data.get("ok"):
            return list(data.get("result") or [])
        code = int(data.get("error_code") or response.status_code)
        raise TelegramError(
            self._clean(str(data.get("description") or f"HTTP {response.status_code}")),
            code=code,
            permanent=code in (401, 404),
        )

    async def answer_callback(self, callback_id: str, text: str = "") -> None:
        await self.call("answerCallbackQuery", callback_query_id=callback_id, text=text or None)


def inline_keyboard(message: Message) -> dict[str, Any]:
    return {
        "inline_keyboard": [
            [{"text": b.label, "callback_data": b.data} for b in row] for row in message.buttons
        ]
    }


class TelegramChannel:
    """Entrega mensajes del outbox por Telegram (HTML, botones en línea)."""

    name = "telegram"

    def __init__(self, client: TelegramClient) -> None:
        self.client = client

    async def send(self, address: str, message: Message) -> str:
        result = await self.client.call(
            "sendMessage",
            chat_id=int(address),
            text=message.text,
            parse_mode="HTML",
            link_preview_options={"is_disabled": True},
            reply_markup=inline_keyboard(message) if message.buttons else None,
        )
        return str(result["message_id"])

    async def edit(self, address: str, external_id: str, message: Message) -> None:
        try:
            await self.client.call(
                "editMessageText",
                chat_id=int(address),
                message_id=int(external_id),
                text=message.text,
                parse_mode="HTML",
                link_preview_options={"is_disabled": True},
                # Un teclado vacío retira los botones de la tarjeta.
                reply_markup=inline_keyboard(message),
            )
        except TelegramError as exc:
            text = exc.description.lower()
            if "message is not modified" in text:
                return
            if "message to edit not found" in text or "message can't be edited" in text:
                raise MessageGone(exc.description) from None
            raise
