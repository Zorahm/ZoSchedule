"""Ручные оповещения от имени бота: Rich Messages (Markdown + медиа) с откатом на обычный режим."""

from __future__ import annotations

import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Literal

from aiogram.exceptions import TelegramBadRequest
from aiogram.types import (
    BufferedInputFile,
    InputMediaAudio,
    InputMediaDocument,
    InputMediaLivePhoto,
    InputMediaPhoto,
    InputMediaVideo,
    InputRichMessage,
    InputRichMessageMedia,
    Message,
)

from app import texts
from app.bot import errors
from app.bot.context import BotContext
from app.bot.store import Target

logger = logging.getLogger(__name__)

MAX_PHOTOS = 10
MAX_PHOTO_BYTES = 5 * 1024 * 1024
MAX_TOTAL_BYTES = 15 * 1024 * 1024
MAX_TEXT_LENGTH = 32_000
_TEXT_LIMIT = 4096

AnnouncementMode = Literal["rich", "standard", "fallback"]

_MARKDOWN_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?m)^#{1,6}\s+\S"),
    re.compile(r"\*\*|__|~~|==|\|\||`|\$\$"),
    re.compile(r"(?<!\w)\*[^*\s][^*\n]*?\*(?!\w)"),
    re.compile(r"(?<!\w)_[^_\s][^_\n]*?_(?!\w)"),
    re.compile(r"\[[^\]]+\]\([^)]+\)"),
    re.compile(r"(?m)^>\s?"),
    re.compile(r"(?m)^(?:[-*+]\s+|\d+\.\s+)"),
    re.compile(r"(?m)^(?:---|\*\*\*|___)\s*$"),
    re.compile(r"(?m)^\|.+\|\s*$"),
    re.compile(r"\$[^$\s][^$\n]*\$"),
    re.compile(r"\[\^[^\]]+\]"),
    re.compile(
        r"<(?:details|summary|u|ins|s|del|b|strong|i|em|mark|sub|sup|code|pre|"
        r"tg-spoiler|tg-collage|tg-slideshow|tg-math|tg-time|tg-emoji|"
        r"tg-button-row|blockquote|footer|hr|h[1-6]|table|aside)\b",
        re.IGNORECASE,
    ),
)

_UNRECOVERABLE_ERRORS: tuple[str, ...] = (
    "chat not found",
    "not enough rights",
    "forbidden",
    "kicked",
    "blocked",
    "deactivated",
    "chat_write_forbidden",
)


class AnnouncementError(ValueError):
    """Ошибка входных данных или состояния отправки оповещения."""

    def __init__(self, message: str, status: int = 422) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


@dataclass(frozen=True, slots=True)
class AnnouncementPhoto:
    data: bytes
    filename: str


def _empty_errors() -> list[str]:
    return []


@dataclass(frozen=True, slots=True)
class AnnouncementResult:
    total: int
    sent: int
    mode: AnnouncementMode
    pin_failed: int = 0
    errors: list[str] = field(default_factory=_empty_errors)


def detect_image_ext(data: bytes) -> str | None:
    """Проверяет формат картинки по сигнатуре файла, не доверяя заголовкам браузера."""
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def validate_announcement(text: str, photos: Sequence[AnnouncementPhoto]) -> None:
    if len(text) > MAX_TEXT_LENGTH:
        raise AnnouncementError(f"Текст длиннее {MAX_TEXT_LENGTH} символов.")
    if len(photos) > MAX_PHOTOS:
        raise AnnouncementError(f"Можно прикрепить не больше {MAX_PHOTOS} картинок.")
    if not text.strip() and not photos:
        raise AnnouncementError("Введите текст или прикрепите картинку.")
    total = 0
    for photo in photos:
        if not photo.data:
            raise AnnouncementError("Один из файлов пуст.")
        if len(photo.data) > MAX_PHOTO_BYTES:
            raise AnnouncementError("Каждая картинка должна быть не больше 5 МБ.")
        if detect_image_ext(photo.data) is None:
            raise AnnouncementError("Поддерживаются только картинки JPEG, PNG и WEBP.")
        total += len(photo.data)
    if total > MAX_TOTAL_BYTES:
        raise AnnouncementError("Суммарный размер картинок превышает 15 МБ.")


def has_markdown(text: str) -> bool:
    """Есть ли в тексте разметка Rich Markdown / GFM / Telegram Rich HTML."""
    return any(pattern.search(text) for pattern in _MARKDOWN_PATTERNS)


def build_rich_message(text: str, photos: Sequence[AnnouncementPhoto]) -> InputRichMessage:
    """Собирает `InputRichMessage` с текстом в Markdown и встроенными картинками (или коллажем)."""
    media = [
        InputRichMessageMedia(
            id=f"p{index}",
            media=InputMediaPhoto(media=BufferedInputFile(photo.data, photo.filename)),
        )
        for index, photo in enumerate(photos, 1)
    ]
    body = text.strip()
    if len(media) == 1:
        block = f"![](tg://photo?id={media[0].id})"
        body = f"{body}\n\n{block}" if body else block
    elif len(media) > 1:
        items = "\n".join(f"![](tg://photo?id={item.id})" for item in media)
        block = f"<tg-collage>\n\n{items}\n\n</tg-collage>"
        body = f"{body}\n\n{block}" if body else block
    return InputRichMessage(markdown=body, media=media or None)


def _split_text(text: str, limit: int = _TEXT_LIMIT) -> list[str]:
    """Режет длинный обычный текст по границам абзацев, строк или пробелов."""
    if len(text) <= limit:
        return [text]
    chunks: list[str] = []
    rest = text
    while len(rest) > limit:
        cut = rest.rfind("\n\n", 0, limit)
        if cut <= 0:
            cut = rest.rfind("\n", 0, limit)
        if cut <= 0:
            cut = rest.rfind(" ", 0, limit)
        if cut <= 0:
            cut = limit
        chunks.append(rest[:cut].rstrip())
        rest = rest[cut:].lstrip()
    if rest:
        chunks.append(rest)
    return chunks


class Announcer:
    def __init__(self, ctx: BotContext) -> None:
        self._ctx = ctx

    async def send(
        self,
        text: str,
        photos: Sequence[AnnouncementPhoto],
        *,
        pin: bool = False,
        rich: bool = True,
    ) -> AnnouncementResult:
        cleaned = text.strip()
        validate_announcement(cleaned, photos)
        targets = self._ctx.load_targets()
        if not targets:
            raise AnnouncementError("Бот ещё не добавлен ни в один чат: напишите /go в группе.")

        use_rich = rich and bool(cleaned) and (has_markdown(cleaned) or (bool(photos) and len(cleaned) > texts.CAPTION_LIMIT))
        sent = 0
        pin_failed = 0
        used_fallback = False
        used_rich = False
        failures: list[str] = []

        for target in targets:
            try:
                message_id, mode = await self._send_to(target, cleaned, photos, use_rich=use_rich)
            except errors.TELEGRAM_ERRORS as error:
                logger.warning("Не удалось отправить оповещение в чат %s: %s", target.chat, error)
                failures.append(f"{target.chat}: {error}")
                continue
            sent += 1
            if mode == "rich":
                used_rich = True
            elif mode == "fallback":
                used_fallback = True
            if pin and not await self._pin(target, message_id):
                pin_failed += 1

        final_mode: AnnouncementMode
        if used_fallback:
            final_mode = "fallback"
        elif used_rich:
            final_mode = "rich"
        else:
            final_mode = "standard"

        return AnnouncementResult(
            total=len(targets),
            sent=sent,
            mode=final_mode,
            pin_failed=pin_failed,
            errors=failures,
        )

    async def _send_to(
        self,
        target: Target,
        text: str,
        photos: Sequence[AnnouncementPhoto],
        *,
        use_rich: bool,
    ) -> tuple[int, AnnouncementMode]:
        if use_rich:
            try:
                sent = await self._ctx.bot.send_rich_message(
                    chat_id=target.chat,
                    rich_message=build_rich_message(text, photos),
                    message_thread_id=target.thread,
                    disable_notification=self._ctx.config.bot.silent,
                )
            except TelegramBadRequest as error:
                if errors.says(error, _UNRECOVERABLE_ERRORS):
                    raise
                # Если клиент/чат не принял Rich Markdown, отправляем обычным сообщением.
                logger.warning(
                    "Telegram отклонил Rich Message для чата %s (%s), шлю обычным форматом",
                    target.chat,
                    error,
                )
                return await self._send_standard(target, text, photos), "fallback"
            return sent.message_id, "rich"
        return await self._send_standard(target, text, photos), "standard"

    async def _send_standard(
        self, target: Target, text: str, photos: Sequence[AnnouncementPhoto]
    ) -> int:
        silent = self._ctx.config.bot.silent
        if not photos:
            first_id: int | None = None
            for chunk in _split_text(text):
                sent = await self._ctx.bot.send_message(
                    chat_id=target.chat,
                    text=chunk,
                    parse_mode=None,
                    message_thread_id=target.thread,
                    disable_notification=silent,
                )
                if first_id is None:
                    first_id = sent.message_id
            assert first_id is not None
            return first_id

        caption_fits = bool(text) and len(text) <= texts.CAPTION_LIMIT
        if len(photos) == 1:
            photo = photos[0]
            sent_photo = await self._ctx.bot.send_photo(
                chat_id=target.chat,
                photo=BufferedInputFile(photo.data, photo.filename),
                caption=text if caption_fits else None,
                parse_mode=None,
                message_thread_id=target.thread,
                disable_notification=silent,
            )
            anchor_id = sent_photo.message_id
        else:
            media: list[
                InputMediaAudio
                | InputMediaDocument
                | InputMediaLivePhoto
                | InputMediaPhoto
                | InputMediaVideo
            ] = [
                InputMediaPhoto(
                    media=BufferedInputFile(photo.data, photo.filename),
                    caption=text if caption_fits and index == 0 else None,
                    parse_mode=None,
                )
                for index, photo in enumerate(photos)
            ]
            messages: list[Message] = await self._ctx.bot.send_media_group(
                chat_id=target.chat,
                media=media,
                message_thread_id=target.thread,
                disable_notification=silent,
            )
            anchor_id = messages[0].message_id

        if text and not caption_fits:
            for chunk in _split_text(text):
                await self._ctx.bot.send_message(
                    chat_id=target.chat,
                    text=chunk,
                    parse_mode=None,
                    message_thread_id=target.thread,
                    disable_notification=silent,
                )
        return anchor_id

    async def _pin(self, target: Target, message_id: int) -> bool:
        try:
            await self._ctx.bot.pin_chat_message(
                chat_id=target.chat, message_id=message_id, disable_notification=True
            )
        except errors.TELEGRAM_ERRORS as error:
            logger.warning("Не удалось закрепить оповещение в чате %s: %s", target.chat, error)
            return False
        return True
