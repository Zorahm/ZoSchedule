"""Ручные оповещения от имени бота (Rich Messages, картинки, закреп) и ручка /api/announce."""

from __future__ import annotations

import aiohttp
import pytest
from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import PinChatMessage, SendRichMessage
from pydantic import SecretStr

from app.bot import store as bot_store
from app.bot.announcements import (
    AnnouncementError,
    AnnouncementPhoto,
    AnnouncementResult,
    build_rich_message,
    has_markdown,
)
from app.bot.service import BotService
from app.config import AppConfig
from app.db import connect
from app.snapshots.service import ScheduleService
from tests.fakes import Clock, FakeRenderer, FakeTelegram
from tests.test_web_api import HEADMAN, OWNER, STRANGER, TUE, FakeSender, auth, call, running

_PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16
_CHAT_1 = "-1001"
_CHAT_2 = "-1002"


def _service(config: AppConfig, telegram: FakeTelegram, *, chats: tuple[str, ...] = (_CHAT_1,)) -> BotService:
    ScheduleService(config).prepare()
    with connect(config.db_path) as conn:
        for chat in chats:
            bot_store.add_target(conn, chat, None)
    bot_cfg = config.bot.model_copy(update={"token": SecretStr("4242:TEST"), "trusted_users": [OWNER]})
    return BotService(config.model_copy(update={"bot": bot_cfg}), telegram.bot, FakeRenderer())


def test_has_markdown_distinguishes_plain_from_rich() -> None:
    assert has_markdown("Всем привет, завтра к 10:10!") is False
    assert has_markdown("Встречаемся у 308 аудитории") is False
    assert has_markdown("# Важно") is True
    assert has_markdown("Завтра **экзамен**") is True
    assert has_markdown("- первый\n- второй") is True
    assert has_markdown("||спойлер||") is True
    assert has_markdown("| A | B |\n|---|---|") is True
    assert has_markdown("<details><summary>Инфо</summary>Текст</details>") is True


def test_build_rich_message_embeds_single_and_collage_photos() -> None:
    p1 = AnnouncementPhoto(data=_PNG, filename="photo_1.png")
    p2 = AnnouncementPhoto(data=_PNG, filename="photo_2.png")

    single = build_rich_message("# Фото", [p1])
    assert single.markdown == "# Фото\n\n![](tg://photo?id=p1)"
    assert single.media is not None and len(single.media) == 1

    collage = build_rich_message("# Альбом", [p1, p2])
    assert collage.markdown == "# Альбом\n\n<tg-collage>\n\n![](tg://photo?id=p1)\n![](tg://photo?id=p2)\n\n</tg-collage>"
    assert collage.media is not None and len(collage.media) == 2


async def test_plain_text_uses_standard_send_without_pin_by_default(
    config: AppConfig, telegram: FakeTelegram
) -> None:
    service = _service(config, telegram, chats=(_CHAT_1, _CHAT_2))
    result = await service.send_announcement("Завтра пары с 10:10", [])

    assert result == AnnouncementResult(total=2, sent=2, mode="standard", pin_failed=0, errors=[])
    assert telegram.kinds() == ["message", "message"]
    assert telegram.texts == ["Завтра пары с 10:10", "Завтра пары с 10:10"]
    assert "pin" not in telegram.kinds()


async def test_markdown_and_photos_use_rich_message_and_optional_pin(
    config: AppConfig, telegram: FakeTelegram
) -> None:
    service = _service(config, telegram)
    photos = [AnnouncementPhoto(data=_PNG, filename="p1.png"), AnnouncementPhoto(data=_PNG, filename="p2.png")]

    result = await service.send_announcement("# Объявление\n\n**Важно**", photos, pin=True, rich=True)

    assert result.mode == "rich" and result.sent == 1 and result.pin_failed == 0
    assert telegram.kinds() == ["rich", "pin"]
    assert telegram.rich_messages == [
        (
            _CHAT_1,
            "# Объявление\n\n**Важно**\n\n<tg-collage>\n\n![](tg://photo?id=p1)\n![](tg://photo?id=p2)\n\n</tg-collage>",
            2,
        )
    ]


async def test_rich_failure_falls_back_to_standard_media_group(
    config: AppConfig, telegram: FakeTelegram
) -> None:
    service = _service(config, telegram)
    telegram.fail(
        SendRichMessage,
        TelegramBadRequest(
            SendRichMessage(chat_id=_CHAT_1, rich_message=build_rich_message("**hi**", [])),
            "Bad Request: rich messages are not supported",
        ),
        times=1,
    )
    photos = [AnnouncementPhoto(data=_PNG, filename="p1.png"), AnnouncementPhoto(data=_PNG, filename="p2.png")]

    result = await service.send_announcement("**Привет**", photos, pin=True, rich=True)

    assert result.mode == "fallback" and result.sent == 1
    assert telegram.kinds() == ["media_group", "pin"]
    assert telegram.media_groups == [(_CHAT_1, 2, "**Привет**")]


async def test_pin_failure_does_not_fail_the_announcement(
    config: AppConfig, telegram: FakeTelegram
) -> None:
    service = _service(config, telegram)
    telegram.fail(
        PinChatMessage,
        TelegramBadRequest(
            PinChatMessage(chat_id=_CHAT_1, message_id=1),
            "Bad Request: not enough rights to manage pinned messages",
        ),
    )

    result = await service.send_announcement("Текст", [], pin=True)
    assert result.sent == 1 and result.pin_failed == 1 and result.errors == []


async def test_rejects_empty_or_invalid_files(config: AppConfig, telegram: FakeTelegram) -> None:
    service = _service(config, telegram)
    with pytest.raises(AnnouncementError):
        await service.send_announcement("   ", [])
    with pytest.raises(AnnouncementError):
        await service.send_announcement("Фото", [AnnouncementPhoto(data=b"not-an-image", filename="x.txt")])


async def test_api_announce_is_owner_only_and_accepts_multipart_photos(
    config: AppConfig, at: Clock
) -> None:
    at(TUE, "10:00")
    sender = FakeSender()
    async with running(config, sender) as client:
        unauth, _ = await call(client, "POST", "/api/announce", json={"text": "x"})
        headman_status, _ = await call(client, "POST", "/api/announce", headers=auth(HEADMAN), json={"text": "x"})
        stranger_status, _ = await call(client, "POST", "/api/announce", headers=auth(STRANGER), json={"text": "x"})

        form = aiohttp.FormData()
        form.add_field("text", "# Привет")
        form.add_field("pin", "0")
        form.add_field("rich", "1")
        form.add_field("photos", _PNG, filename="card.png", content_type="image/png")
        ok_status, body = await call(client, "POST", "/api/announce", headers=auth(OWNER), data=form)

        bad_form = aiohttp.FormData()
        bad_form.add_field("text", "Плохой файл")
        bad_form.add_field("photos", b"hello", filename="bad.png", content_type="image/png")
        bad_status, _ = await call(client, "POST", "/api/announce", headers=auth(OWNER), data=bad_form)

    assert unauth == 401
    assert headman_status == 403 and stranger_status == 403
    assert ok_status == 200 and body["sent"] == 1 and body["mode"] == "rich"
    assert len(sender.announcements) == 1
    text, photos, pin, rich = sender.announcements[0]
    assert text == "# Привет" and len(photos) == 1 and pin is False and rich is True
    assert bad_status == 422


async def test_api_announce_returns_502_when_all_chats_fail(config: AppConfig, at: Clock) -> None:
    at(TUE, "10:00")
    sender = FakeSender()
    sender.announce_result = AnnouncementResult(total=1, sent=0, mode="standard", errors=["-1: kicked"])
    async with running(config, sender) as client:
        status, body = await call(client, "POST", "/api/announce", headers=auth(OWNER), json={"text": "Привет"})
    assert status == 502 and body["sent"] == 0 and body["errors"] == ["-1: kicked"]
