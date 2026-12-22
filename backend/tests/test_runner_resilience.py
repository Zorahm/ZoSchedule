"""Сбой запуска бота не должен останавливать мини-приложение в Telegram."""

from __future__ import annotations

import asyncio
import datetime as dt
import socket
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import Any

import aiohttp
import pytest
from aiogram.exceptions import TelegramNetworkError, TelegramUnauthorizedError
from aiogram.methods import GetMe
from pydantic import SecretStr

from app.attendance.models import JournalDay
from app.attendance.report import ReportError
from app.bot import runner
from app.bot.service import BotService
from app.config import AppConfig, BotConfig, WebConfig
from app.snapshots.service import ScheduleService
from app.web import server as web_server
from tests.fakes import FakeRenderer, FakeTelegram

TOKEN = "4242:TEST"


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _web_config(config: AppConfig, *, enabled: bool = True, port: int = 8080) -> AppConfig:
    return config.model_copy(
        update={
            "bot": BotConfig(token=SecretStr(TOKEN), trusted_users=[7]),
            "web": WebConfig(
                host="127.0.0.1",
                port=port,
                public_url="https://journal.example.org" if enabled else "",
            ),
        }
    )


async def _wait_healthz(port: int) -> dict[str, Any]:
    url = f"http://127.0.0.1:{port}/healthz"
    async with aiohttp.ClientSession() as client:
        async with asyncio.timeout(5):
            while True:
                try:
                    async with client.get(url) as response:
                        assert response.status == 200
                        data: dict[str, Any] = await response.json()
                        return data
                except aiohttp.ClientConnectorError:
                    await asyncio.sleep(0.02)


async def test_polling_retries_after_startup_failure_without_closing_session(
    config: AppConfig, telegram: FakeTelegram
) -> None:
    app_config = _web_config(config, enabled=False)
    ScheduleService(app_config).prepare()
    service = BotService(app_config, telegram.bot, FakeRenderer())
    dispatcher = runner.build_dispatcher(service)
    # _on_startup swallows its own getMe failure; the second call is Dispatcher._polling's
    # fatal getMe(), which crashes start_polling() before retries in _listen_updates begin.
    telegram.fail(GetMe, TelegramNetworkError(GetMe(), "proxy down"), times=2)

    closed = False
    original_close = telegram.bot.session.close

    async def spy_close() -> None:
        nonlocal closed
        closed = True
        await original_close()

    telegram.bot.session.close = spy_close  # type: ignore[method-assign]

    task = asyncio.create_task(runner.run_polling(dispatcher, telegram.bot, retry_seconds=0.02))
    try:
        async with asyncio.timeout(5):
            while telegram.tried.count("GetUpdates") == 0:
                await asyncio.sleep(0.02)
        assert not closed
    finally:
        await dispatcher.stop_polling()
        await task


async def test_run_forever_keeps_mini_app_alive_when_polling_fails_to_start(
    config: AppConfig, telegram: FakeTelegram, monkeypatch: pytest.MonkeyPatch
) -> None:
    port = _free_port()
    app_config = _web_config(config, port=port)
    ScheduleService(app_config).prepare()
    telegram.fail(GetMe, TelegramUnauthorizedError(GetMe(), "Unauthorized"))
    service = BotService(app_config, telegram.bot, FakeRenderer())

    @asynccontextmanager
    async def fake_open_service(*args: Any, **kwargs: Any) -> AsyncGenerator[BotService]:
        yield service

    monkeypatch.setattr(runner, "open_service", fake_open_service)
    monkeypatch.setattr(runner, "POLLING_RETRY_SECONDS", 60)

    task = asyncio.create_task(runner.run_forever(app_config))
    try:
        health = await _wait_healthz(port)
        assert health == {"ok": True}
        assert not task.done()
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task


async def test_run_forever_keeps_mini_app_alive_when_bot_creation_fails(
    config: AppConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    port = _free_port()
    app_config = _web_config(config, port=port)
    ScheduleService(app_config).prepare()

    def broken_bot(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("bot client failed to initialize")

    captured_sender: list[web_server.ReportSender] = []
    real_serve = web_server.serve

    async def spy_serve(cfg: AppConfig, sender: web_server.ReportSender) -> None:
        captured_sender.append(sender)
        await real_serve(cfg, sender)

    monkeypatch.setattr(runner, "make_bot", broken_bot)
    monkeypatch.setattr(web_server, "serve", spy_serve)

    task = asyncio.create_task(runner.run_forever(app_config))
    try:
        health = await _wait_healthz(port)
        assert health == {"ok": True}
        assert len(captured_sender) == 1
        dummy_day = JournalDay(
            date=dt.date(2026, 9, 29),
            state="open",
            opens_at=None,
            pairs=[],
            students=[],
        )
        with pytest.raises(ReportError) as raised:
            await captured_sender[0].send_attendance_report(7, dummy_day, titles=True)
        assert raised.value.status == 503
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task


async def test_run_forever_still_fails_without_mini_app_when_bot_creation_fails(
    config: AppConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    app_config = _web_config(config, enabled=False)
    ScheduleService(app_config).prepare()

    def broken_bot(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("bot client failed to initialize")

    monkeypatch.setattr(runner, "make_bot", broken_bot)

    with pytest.raises(RuntimeError, match="bot client failed to initialize"):
        await runner.run_forever(app_config)
