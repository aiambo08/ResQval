"""Tareas en segundo plano de Telegram: entrega del outbox y recepción de updates.

- **Entrega:** toma del outbox el mensaje más antiguo de cada chat, lo envía (o edita la
  tarjeta) y anota el resultado. Los fallos transitorios se reintentan con espera creciente.
- **Recepción:** con `RESQVAL_PUBLIC_URL`, registra el webhook (Telegram llama a
  `/api/telegram/webhook`); sin ella, consulta a Telegram por long polling (desarrollo local).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging

from fastapi.concurrency import run_in_threadpool

from resqval.bot import Bot
from resqval.channels import Channel, DeliveryError, MessageGone
from resqval.channels.telegram import TelegramChannel, TelegramClient, TelegramError
from resqval.config import Settings
from resqval.schemas import TelegramOut
from resqval.service import Service

log = logging.getLogger("resqval.worker")

DELIVERY_IDLE_SECONDS = 0.5
SETUP_RETRY_SECONDS = 10.0
POLL_ERROR_SECONDS = 5.0
WEBHOOK_PATH = "/api/telegram/webhook"


async def deliver_once(service: Service, channel: Channel) -> int:
    """Entrega una tanda del outbox. Devuelve cuántos mensajes intentó."""
    batch = await run_in_threadpool(service.due_deliveries)
    for item in batch:
        try:
            if item.mode == "edit" and item.targets:
                gone: list[str] = []
                for target in item.targets:
                    try:
                        await channel.edit(item.address, target, item.message)
                    except MessageGone:
                        gone.append(target)
                external_id = None
                if len(gone) == len(item.targets):
                    # Ninguna copia sigue en el chat: se envía la tarjeta de nuevo.
                    external_id = await channel.send(item.address, item.message)
                await run_in_threadpool(service.delivery_sent, item.id, external_id, gone)
            else:
                external_id = await channel.send(item.address, item.message)
                await run_in_threadpool(service.delivery_sent, item.id, external_id)
        except DeliveryError as exc:
            log.warning("Entrega %s a %s falló: %s", item.id, item.address, exc)
            await run_in_threadpool(
                lambda i=item, e=exc: service.delivery_failed(
                    i.id, str(e), permanent=e.permanent, retry_after=e.retry_after
                )
            )
        except Exception as exc:  # noqa: BLE001 — un fallo de programación no debe parar la cola
            log.exception("Error inesperado entregando %s", item.id)
            await run_in_threadpool(
                lambda i=item, e=exc: service.delivery_failed(i.id, f"{type(e).__name__}: {e}")
            )
    return len(batch)


class TelegramRuntime:
    """Arranca y detiene las tareas de Telegram junto con la aplicación."""

    def __init__(
        self,
        settings: Settings,
        service: Service,
        bot: Bot,
        client: TelegramClient | None = None,
    ) -> None:
        self.settings = settings
        self.service = service
        self.bot = bot
        self.client = client or TelegramClient(settings.telegram_bot_token)
        self.channel = TelegramChannel(self.client)
        self.mode: str = "webhook" if settings.public_url else "polling"
        self.username: str | None = None
        self._tasks: list[asyncio.Task[None]] = []

    def start(self) -> None:
        self._status(ok=False)
        self._tasks = [
            asyncio.create_task(self._deliveries(), name="telegram-deliveries"),
            asyncio.create_task(self._receive(), name="telegram-receive"),
        ]

    async def stop(self) -> None:
        for task in self._tasks:
            task.cancel()
        for task in self._tasks:
            with contextlib.suppress(asyncio.CancelledError):
                await task
        await self.client.close()

    def _status(self, *, ok: bool, error: str = "") -> None:
        self.service.set_telegram_status(
            TelegramOut(
                enabled=True,
                mode=self.mode,  # type: ignore[arg-type]
                bot_username=self.username,
                ok=ok,
                error=error,
            )
        )

    async def _deliveries(self) -> None:
        while True:
            try:
                sent = await deliver_once(self.service, self.channel)
            except Exception:  # noqa: BLE001
                log.exception("Fallo en la cola de entregas")
                sent = 0
            if not sent:
                await asyncio.sleep(DELIVERY_IDLE_SECONDS)

    async def _setup(self) -> None:
        """Identifica el bot y registra (o retira) el webhook; reintenta hasta lograrlo."""
        while True:
            try:
                me = await self.client.get_me()
                self.username = me.get("username")
                if self.mode == "webhook":
                    url = f"{self.settings.public_url}{WEBHOOK_PATH}"
                    await self.client.set_webhook(url, self.settings.telegram_webhook_secret)
                    log.info("Telegram: @%s por webhook en %s", self.username, url)
                else:
                    await self.client.delete_webhook()
                    log.info("Telegram: @%s por long polling (sin URL pública)", self.username)
                self._status(ok=True)
                return
            except TelegramError as exc:
                hint = " (¿token del bot correcto?)" if exc.code in (401, 404) else ""
                log.error("Telegram no disponible: %s%s", exc, hint)
                self._status(ok=False, error=f"{exc}{hint}")
                await asyncio.sleep(SETUP_RETRY_SECONDS * (6 if hint else 1))

    async def _receive(self) -> None:
        await self._setup()
        if self.mode == "webhook":
            return
        offset: int | None = None
        while True:
            try:
                updates = await self.client.get_updates(offset)
            except TelegramError as exc:
                log.warning("Long polling: %s", exc)
                self._status(ok=False, error=str(exc))
                await asyncio.sleep(POLL_ERROR_SECONDS)
                continue
            self._status(ok=True)
            for update in updates:
                if isinstance(update.get("update_id"), int):
                    offset = update["update_id"] + 1
                answer = await run_in_threadpool(self.bot.handle_safe, update)
                if answer is not None:
                    try:
                        await self.client.answer_callback(answer.callback_id, answer.text)
                    except TelegramError as exc:
                        log.info("No se pudo responder al botón: %s", exc)
