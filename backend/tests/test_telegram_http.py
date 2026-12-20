"""Webhook de Telegram y cliente de la Bot API (con transporte HTTP simulado)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx2
import pytest
from conftest import cid
from fastapi.testclient import TestClient

from resqval.api.app import create_app
from resqval.channels import Button, Message, MessageGone
from resqval.channels.telegram import TelegramChannel, TelegramClient, TelegramError
from resqval.config import Settings
from resqval.worker import WEBHOOK_PATH

TOKEN = "123456:ABC-token-de-prueba"


@pytest.fixture
def tg_settings(tmp_path: Path) -> Settings:
    return Settings(
        db_path=tmp_path / "tg.sqlite",
        operator_token="token-director-123",
        telegram_bot_token=TOKEN,
        _env_file=None,
    )


def update(text: str, update_id: int = 1) -> dict:
    return {
        "update_id": update_id,
        "message": {
            "message_id": 1,
            "chat": {"id": 42, "type": "private"},
            "from": {"id": 42, "first_name": "Ana"},
            "text": text,
        },
    }


def test_webhook_requires_the_secret(tg_settings: Settings) -> None:
    with TestClient(create_app(tg_settings, background=False)) as client:
        assert client.post(WEBHOOK_PATH, json=update("hola")).status_code == 403
        headers = {"X-Telegram-Bot-Api-Secret-Token": "otro"}
        assert client.post(WEBHOOK_PATH, json=update("hola"), headers=headers).status_code == 403

        headers = {"X-Telegram-Bot-Api-Secret-Token": tg_settings.telegram_webhook_secret}
        response = client.post(
            WEBHOOK_PATH, json=update("Pelea en la puerta norte"), headers=headers
        )
        assert response.status_code == 200 and response.json() == {}
        state = client.get("/api/state", headers={"Authorization": "Bearer token-director-123"})
        incidents = state.json()["incidents"]
        assert len(incidents) == 1 and incidents[0]["source"] == "telegram"
        assert state.json()["telegram"]["enabled"] is True
        assert state.json()["telegram"]["mode"] == "polling"

        # Un cuerpo inválido no provoca reintentos infinitos de Telegram.
        bad = client.post(WEBHOOK_PATH, content=b"no-json", headers=headers)
        assert bad.status_code == 200


def test_webhook_answers_buttons_inline(tg_settings: Settings) -> None:
    headers = {"X-Telegram-Bot-Api-Secret-Token": tg_settings.telegram_webhook_secret}
    body = {
        "update_id": 7,
        "callback_query": {"id": "cb-1", "from": {"id": 42}, "data": "a:999:accept"},
    }
    with TestClient(create_app(tg_settings, background=False)) as client:
        response = client.post(WEBHOOK_PATH, json=body, headers=headers)
    assert response.json()["method"] == "answerCallbackQuery"
    assert response.json()["callback_query_id"] == "cb-1"


def test_webhook_disabled_without_token(client: TestClient) -> None:
    assert client.post(WEBHOOK_PATH, json=update("hola")).status_code == 404


def test_api_does_not_accept_internal_commands(director_client: TestClient) -> None:
    body = {"type": "link_telegram", "command_id": cid(), "code": "abcdefgh", "chat_id": 1}
    assert director_client.post("/api/commands", json=body).status_code == 422


def test_invite_from_the_sala(director_client: TestClient) -> None:
    create = {"type": "create_actor", "command_id": cid(), "name": "Marta", "roles": ["staff"]}
    actor_id = director_client.post("/api/commands", json=create).json()["actor_id"]
    invite = {"type": "invite_actor", "command_id": cid(), "actor_id": actor_id}
    assert director_client.post("/api/commands", json=invite).status_code == 200
    actor = director_client.get("/api/state").json()["actors"][0]
    assert len(actor["invite_code"]) >= 12 and actor["telegram_linked"] is False


# ---------------------------------------------------------------- cliente


def client_with(handler) -> TelegramClient:
    return TelegramClient(TOKEN, transport=httpx2.MockTransport(handler))


def test_client_sends_html_with_inline_keyboard() -> None:
    seen: list[dict] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        assert request.url.path == f"/bot{TOKEN}/sendMessage"
        seen.append(json.loads(request.content))
        return httpx2.Response(200, json={"ok": True, "result": {"message_id": 77}})

    async def run() -> str:
        client = client_with(handler)
        try:
            message = Message("<b>Hola</b>", [[Button("Acepto", "a:1:accept")]])
            return await TelegramChannel(client).send("42", message)
        finally:
            await client.close()

    assert asyncio.run(run()) == "77"
    assert seen[0]["parse_mode"] == "HTML" and seen[0]["chat_id"] == 42
    keyboard = seen[0]["reply_markup"]["inline_keyboard"]
    assert keyboard == [[{"text": "Acepto", "callback_data": "a:1:accept"}]]


@pytest.mark.parametrize(
    ("status", "body", "permanent", "retry_after"),
    [
        (
            429,
            {
                "ok": False,
                "error_code": 429,
                "description": "Too Many Requests",
                "parameters": {"retry_after": 7},
            },
            False,
            7.0,
        ),
        (
            403,
            {"ok": False, "error_code": 403, "description": "Forbidden: bot was blocked"},
            True,
            None,
        ),
        (502, {}, False, None),
    ],
)
def test_client_error_mapping(status, body, permanent, retry_after) -> None:
    async def run() -> TelegramError:
        client = client_with(lambda _: httpx2.Response(status, json=body))
        try:
            await client.call("sendMessage", chat_id=1, text="x")
        except TelegramError as exc:
            return exc
        finally:
            await client.close()
        raise AssertionError("debía fallar")

    error = asyncio.run(run())
    assert error.permanent is permanent and error.retry_after == retry_after
    assert TOKEN not in str(error)


def test_network_errors_never_leak_the_token() -> None:
    def handler(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError(f"no se pudo conectar a {request.url}")

    async def run() -> TelegramError:
        client = client_with(handler)
        try:
            await client.get_me()
        except TelegramError as exc:
            return exc
        finally:
            await client.close()
        raise AssertionError("debía fallar")

    error = asyncio.run(run())
    assert TOKEN not in str(error) and not error.permanent


def test_edit_not_modified_is_success_and_missing_is_gone() -> None:
    answers = iter(
        [
            {"ok": False, "error_code": 400, "description": "Bad Request: message is not modified"},
            {
                "ok": False,
                "error_code": 400,
                "description": "Bad Request: message to edit not found",
            },
        ]
    )

    async def run() -> None:
        client = client_with(lambda _: httpx2.Response(400, json=next(answers)))
        channel = TelegramChannel(client)
        try:
            await channel.edit("42", "1", Message("x"))
            with pytest.raises(MessageGone):
                await channel.edit("42", "1", Message("x"))
        finally:
            await client.close()

    asyncio.run(run())


# ---------------------------------------------------------------- configuración


def test_public_url_must_be_https(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RESQVAL_PUBLIC_URL", "http://ejemplo.com")
    with pytest.raises(ValueError):
        Settings(_env_file=None)
    monkeypatch.setenv("RESQVAL_PUBLIC_URL", "https://ejemplo.com/")
    assert Settings(_env_file=None).public_url == "https://ejemplo.com"


def test_webhook_secret_is_derived_and_valid_for_telegram() -> None:
    a = Settings(telegram_bot_token="1:a", _env_file=None).telegram_webhook_secret
    b = Settings(telegram_bot_token="1:b", _env_file=None).telegram_webhook_secret
    assert a != b and len(a) == 64 and a.isalnum()


def test_polling_runtime_end_to_end(tmp_path: Path) -> None:
    """Arranque en modo polling: un aviso entra por getUpdates y el acuse sale por sendMessage."""
    from resqval.bot import Bot
    from resqval.festival import load_festival
    from resqval.service import Service
    from resqval.worker import TelegramRuntime

    calls: list[str] = []
    sent: list[dict] = []
    served = False

    async def handler(request: httpx2.Request) -> httpx2.Response:
        nonlocal served
        method = request.url.path.rsplit("/", 1)[-1]
        calls.append(method)
        if method == "getMe":
            return httpx2.Response(200, json={"ok": True, "result": {"username": "resqval_bot"}})
        if method == "getUpdates":
            if not served:
                served = True
                result = [update("Persona desmayada en los baños", update_id=500)]
                return httpx2.Response(200, json={"ok": True, "result": result})
            await asyncio.sleep(0.05)
            return httpx2.Response(200, json={"ok": True, "result": []})
        if method == "getWebhookInfo":
            return httpx2.Response(200, json={"ok": True, "result": {"url": ""}})
        if method == "sendMessage":
            sent.append(json.loads(request.content))
            return httpx2.Response(200, json={"ok": True, "result": {"message_id": len(sent)}})
        return httpx2.Response(200, json={"ok": True, "result": True})

    settings = Settings(db_path=tmp_path / "rt.sqlite", telegram_bot_token=TOKEN, _env_file=None)

    async def run() -> Service:
        service = Service(settings.db_path, load_festival())
        runtime = TelegramRuntime(
            settings,
            service,
            Bot(service),
            client=TelegramClient(TOKEN, transport=httpx2.MockTransport(handler)),
        )
        runtime.start()
        for _ in range(100):
            if sent:
                break
            await asyncio.sleep(0.05)
        await runtime.stop()
        return service

    service = asyncio.run(run())
    try:
        assert calls[:3] == ["getMe", "getWebhookInfo", "deleteWebhook"]
        assert sent and "recibido" in sent[0]["text"] and sent[0]["chat_id"] == 42
        state = service.snapshot()
        assert state.telegram.ok and state.telegram.bot_username == "resqval_bot"
        assert state.incidents[0].zone_id == "banos"
    finally:
        service.close()


def test_local_polling_never_steals_the_production_webhook(tmp_path: Path) -> None:
    """Mismo bot en local y en producción: el local avisa y no toca el webhook de producción."""
    from resqval.bot import Bot
    from resqval.festival import load_festival
    from resqval.service import Service
    from resqval.worker import TelegramRuntime

    calls: list[str] = []
    production = "https://resqval.up.railway.app/api/telegram/webhook"

    async def handler(request: httpx2.Request) -> httpx2.Response:
        method = request.url.path.rsplit("/", 1)[-1]
        calls.append(method)
        if method == "getMe":
            return httpx2.Response(200, json={"ok": True, "result": {"username": "resqval_bot"}})
        if method == "getWebhookInfo":
            return httpx2.Response(200, json={"ok": True, "result": {"url": production}})
        return httpx2.Response(200, json={"ok": True, "result": []})

    settings = Settings(db_path=tmp_path / "rt.sqlite", telegram_bot_token=TOKEN, _env_file=None)

    async def run() -> Service:
        service = Service(settings.db_path, load_festival())
        runtime = TelegramRuntime(
            settings,
            service,
            Bot(service),
            client=TelegramClient(TOKEN, transport=httpx2.MockTransport(handler)),
        )
        runtime.start()
        for _ in range(40):
            if service.snapshot().telegram.error:
                break
            await asyncio.sleep(0.05)
        await asyncio.sleep(0.2)
        await runtime.stop()
        return service

    service = asyncio.run(run())
    try:
        assert "deleteWebhook" not in calls and "getUpdates" not in calls
        status = service.snapshot().telegram
        assert not status.ok and production in (status.error or "")
    finally:
        service.close()
