"""Проверки режима relay: брокер, удалённая сессия aiogram, `/internal/*` и воркер."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import aiohttp
import pytest
from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest, TelegramNetworkError
from aiogram.types import BufferedInputFile
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from pydantic import SecretStr, ValidationError

from app.config import AppConfig, BotConfig, GroupConfig, WebConfig
from app.relay.broker import RelayBroker, RemoteTelegramSession
from app.relay.models import RelayResult
from app.relay.routes import build_internal_app
from app.relay.worker import RelayWorker, WorkerConfig, redact_token
from app.web import server as web_server
from tests.test_web_api import FakeSender

TOKEN = "4242:TEST_SECRET_TOKEN"
INTERNAL = "relay-internal-secret-token-12345"
AUTH_HEADER = {"Authorization": f"Bearer {INTERNAL}"}


def _relay_config(config: AppConfig) -> AppConfig:
    return config.model_copy(
        update={
            "bot": BotConfig(
                token=SecretStr(TOKEN),
                mode="relay",
                internal_token=SecretStr(INTERNAL),
                trusted_users=[7],
            ),
            "web": WebConfig(public_url="https://journal.example.org"),
        }
    )


def test_config_validation_for_relay_mode() -> None:
    with pytest.raises(ValidationError):
        AppConfig(
            group=GroupConfig(name="ОККИПд-307"),
            bot=BotConfig(token=SecretStr(TOKEN), mode="relay"),
            web=WebConfig(public_url="https://journal.example.org"),
        )
    with pytest.raises(ValidationError):
        AppConfig(
            group=GroupConfig(name="ОККИПд-307"),
            bot=BotConfig(token=SecretStr(TOKEN), mode="relay", internal_token=SecretStr("short")),
            web=WebConfig(public_url="https://journal.example.org"),
        )
    with pytest.raises(ValidationError):
        AppConfig(
            group=GroupConfig(name="ОККИПд-307"),
            bot=BotConfig(token=SecretStr(TOKEN), mode="relay", internal_token=SecretStr(INTERNAL)),
            web=WebConfig(public_url=""),
        )
    ok = AppConfig(
        group=GroupConfig(name="ОККИПд-307"),
        bot=BotConfig(token=SecretStr(TOKEN), mode="relay", internal_token=SecretStr(INTERNAL)),
        web=WebConfig(public_url="https://journal.example.org"),
    )
    assert ok.bot.mode == "relay"


def test_worker_config_validation_and_redaction() -> None:
    with pytest.raises(ValidationError):
        WorkerConfig(
            bot_token=SecretStr(TOKEN),
            internal_token=SecretStr(INTERNAL),
            remote_url="http://insecure.example.org",
        )
    with pytest.raises(ValidationError):
        WorkerConfig(
            bot_token=SecretStr(TOKEN),
            internal_token=SecretStr("tiny"),
            remote_url="https://journal.example.org",
        )
    assert TOKEN not in redact_token(f"https://api.telegram.org/bot{TOKEN}/getMe failed", TOKEN)


async def test_internal_routes_auth_and_validation(config: AppConfig) -> None:
    broker = RelayBroker()

    async def noop_feed(_: dict[str, Any]) -> None:
        return None

    internal = build_internal_app(
        internal_token=INTERNAL,
        broker=broker,
        get_offset=lambda: 77,
        feed_update=noop_feed,
    )
    app = web_server.build_app(_relay_config(config), FakeSender(), internal_app=internal)
    async with TestClient(TestServer(app)) as client:
        for method, path in (
            ("GET", "/internal/healthz"),
            ("GET", "/internal/offset"),
            ("POST", "/internal/updates"),
            ("GET", "/internal/tg/next?wait=0"),
            ("POST", "/internal/tg/result/abc"),
        ):
            async with client.request(method, path) as r_missing:
                assert r_missing.status == 401
            async with client.request(
                method, path, headers={"Authorization": "Bearer wrong-token"}
            ) as r_wrong:
                assert r_wrong.status == 401

        async with client.get("/internal/offset", headers=AUTH_HEADER) as r_ok:
            assert r_ok.status == 200
            assert await r_ok.json() == {"offset": 77}
            assert "Content-Security-Policy" not in r_ok.headers

        async with client.get("/internal/tg/next?wait=bad", headers=AUTH_HEADER) as r_bad_wait:
            assert r_bad_wait.status == 400

        async with client.post(
            "/internal/updates", headers=AUTH_HEADER, json={"update_id": True}
        ) as r_bad_upd:
            assert r_bad_upd.status == 422

        async with client.post(
            "/internal/tg/result/unknown",
            headers=AUTH_HEADER,
            json={"status_code": 200, "body": "{}"},
        ) as r_unknown:
            assert r_unknown.status == 404

        async with client.get("/healthz") as r_pub:
            assert r_pub.status == 200
            assert await r_pub.json() == {"ok": True}
            assert "Content-Security-Policy" in r_pub.headers


async def test_remote_session_errors_timeout_and_stream() -> None:
    broker = RelayBroker()
    session = RemoteTelegramSession(broker, timeout=0.05)
    bot = Bot(TOKEN, session=session)
    try:
        with pytest.raises(TelegramNetworkError, match="Remote relay timeout"):
            await bot.get_me()
        # Просроченный вызов не должен уходить воркеру после таймаута.
        assert await broker.next_call(0.01) is None

        async def reply_bad_request() -> None:
            call = await broker.next_call(1.0)
            assert call is not None and call.method == "getMe"
            broker.complete(
                call.id,
                RelayResult(
                    status_code=400,
                    body=json.dumps({"ok": False, "error_code": 400, "description": "Bad Request: oops"}),
                ),
            )

        task = asyncio.create_task(reply_bad_request())
        with pytest.raises(TelegramBadRequest, match="oops"):
            await bot.get_me()
        await task

        async def reply_net_error() -> None:
            call = await broker.next_call(1.0)
            assert call is not None
            broker.complete(call.id, RelayResult(network_error="worker offline"))

        task = asyncio.create_task(reply_net_error())
        with pytest.raises(TelegramNetworkError, match="worker offline"):
            await bot.get_me()
        await task

        with pytest.raises(NotImplementedError):
            async for _ in session.stream_content("https://example.org/file"):
                pass
    finally:
        await bot.session.close()


async def test_end_to_end_worker_updates_and_large_photo(config: AppConfig) -> None:
    broker = RelayBroker()
    session = RemoteTelegramSession(broker, timeout=10.0)
    bot = Bot(TOKEN, session=session)
    received_updates: list[int] = []
    sent_calls: list[dict[str, Any]] = []
    png_bytes = b"\x89PNG\r\n\x1a\n" + (b"Z" * 350_000)  # больше публичного лимита 256 КБ
    first_update_failed = False

    async def feed_update(payload: dict[str, Any]) -> None:
        nonlocal first_update_failed
        uid = int(payload["update_id"])
        if not first_update_failed:
            first_update_failed = True
            raise RuntimeError("transient server error")
        received_updates.append(uid)
        await bot.send_photo(
            chat_id=-100123,
            photo=BufferedInputFile(png_bytes, filename="schedule.png"),
            caption="<b>Неделя</b>",
        )

    internal = build_internal_app(
        internal_token=INTERNAL,
        broker=broker,
        get_offset=lambda: 100,
        feed_update=feed_update,
    )
    ru_app = web_server.build_app(_relay_config(config), FakeSender(), internal_app=internal)

    pending_batches: list[list[dict[str, Any]]] = [[{"update_id": 100, "message": {}}]]
    seen_offsets: list[int | None] = []

    async def tg_get_updates(request: web.Request) -> web.Response:
        data = await request.json()
        seen_offsets.append(data.get("offset"))
        if pending_batches:
            return web.json_response({"ok": True, "result": pending_batches.pop(0)})
        await asyncio.sleep(0.05)
        return web.json_response({"ok": True, "result": []})

    async def tg_send_photo(request: web.Request) -> web.Response:
        reader = await request.multipart()
        parts: dict[str, Any] = {}
        while part := await reader.next():
            assert isinstance(part, aiohttp.BodyPartReader)
            name = part.name or ""
            if part.filename:
                parts[name] = (part.filename, await part.read())
            else:
                parts[name] = await part.text()
        sent_calls.append(parts)
        return web.json_response(
            {
                "ok": True,
                "result": {
                    "message_id": 55,
                    "date": 1700000000,
                    "chat": {"id": -100123, "type": "supergroup"},
                },
            }
        )

    tg_app = web.Application()
    tg_app.router.add_post(f"/bot{TOKEN}/getUpdates", tg_get_updates)
    tg_app.router.add_post(f"/bot{TOKEN}/sendPhoto", tg_send_photo)

    async with TestServer(ru_app) as ru_server, TestServer(tg_app) as tg_server:
        ru_url = str(ru_server.make_url("")).rstrip("/")
        tg_url = str(tg_server.make_url("")).rstrip("/")
        worker_cfg = WorkerConfig.model_construct(
            bot_token=SecretStr(TOKEN),
            internal_token=SecretStr(INTERNAL),
            remote_url=ru_url,
            api_base=tg_url,
            call_concurrency=2,
            poll_timeout=1,
            retry_seconds=0.05,
        )
        worker_task = asyncio.create_task(RelayWorker(worker_cfg).run())
        try:
            async with asyncio.timeout(5):
                while not sent_calls or len(seen_offsets) < 2:
                    await asyncio.sleep(0.02)
        finally:
            worker_task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await worker_task
            await bot.session.close()

    assert first_update_failed is True
    assert received_updates == [100]
    assert seen_offsets[0] == 100
    assert seen_offsets[1] == 101
    assert len(sent_calls) == 1
    assert sent_calls[0]["chat_id"] == "-100123"
    assert sent_calls[0]["caption"] == "<b>Неделя</b>"
    photo_ref = sent_calls[0]["photo"]
    assert isinstance(photo_ref, str) and photo_ref.startswith("attach://")
    attach_key = photo_ref.removeprefix("attach://")
    photo_name, photo_data = sent_calls[0][attach_key]
    assert photo_name == "schedule.png"
    assert photo_data == png_bytes
