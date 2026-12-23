"""Очередь исходящих вызовов Telegram и aiohttp-независимая сессия aiogram."""

from __future__ import annotations

import asyncio
import base64
import time
import uuid
from collections.abc import AsyncGenerator
from dataclasses import dataclass
from typing import Any, cast

from aiogram import Bot
from aiogram.client.session.base import BaseSession
from aiogram.exceptions import TelegramNetworkError
from aiogram.methods import TelegramMethod
from aiogram.methods.base import TelegramType
from aiogram.types import InputFile

from app.relay.models import RelayCall, RelayFile, RelayResult


@dataclass(slots=True)
class _PendingCall:
    call: RelayCall
    deadline: float
    future: asyncio.Future[RelayResult]


class RelayBroker:
    """Связывает корутины сервера с long-poll запросами удалённого воркера."""

    def __init__(self) -> None:
        self._queue: asyncio.Queue[_PendingCall] = asyncio.Queue()
        self._inflight: dict[str, _PendingCall] = {}
        self.worker_connected = asyncio.Event()

    @property
    def pending_count(self) -> int:
        return len(self._inflight)

    async def enqueue(
        self,
        *,
        method: str,
        fields: dict[str, str],
        files: list[RelayFile],
        timeout: float,
    ) -> RelayResult:
        loop = asyncio.get_running_loop()
        call_id = uuid.uuid4().hex
        call = RelayCall(id=call_id, method=method, fields=fields, files=files, timeout=timeout)
        future: asyncio.Future[RelayResult] = loop.create_future()
        entry = _PendingCall(call=call, deadline=time.monotonic() + timeout, future=future)
        self._inflight[call_id] = entry
        self._queue.put_nowait(entry)
        try:
            return await asyncio.wait_for(future, timeout=timeout)
        finally:
            self._inflight.pop(call_id, None)

    async def next_call(self, wait_seconds: float) -> RelayCall | None:
        self.worker_connected.set()
        end = time.monotonic() + wait_seconds
        while True:
            remaining = end - time.monotonic()
            if remaining <= 0:
                return None
            try:
                entry = await asyncio.wait_for(self._queue.get(), timeout=remaining)
            except TimeoutError:
                return None
            # Уже отменённый или просроченный вызов воркеру не отдаём.
            if entry.future.done() or time.monotonic() >= entry.deadline:
                self._inflight.pop(entry.call.id, None)
                continue
            return entry.call

    def complete(self, call_id: str, result: RelayResult) -> bool:
        entry = self._inflight.pop(call_id, None)
        if entry is None or entry.future.done():
            return False
        entry.future.set_result(result)
        return True

    async def close(self) -> None:
        for entry in list(self._inflight.values()):
            if not entry.future.done():
                entry.future.set_exception(TimeoutError("Relay broker closed"))
        self._inflight.clear()


class RemoteTelegramSession(BaseSession):
    """Сессия aiogram, передающая вызовы Bot API воркеру через `RelayBroker`."""

    def __init__(self, broker: RelayBroker, timeout: float = 60.0) -> None:
        super().__init__(timeout=timeout)
        self._broker = broker

    async def close(self) -> None:
        await self._broker.close()

    async def _serialize(
        self, bot: Bot, method: TelegramMethod[TelegramType]
    ) -> tuple[dict[str, str], list[RelayFile]]:
        fields: dict[str, str] = {}
        raw_files: dict[str, InputFile] = {}
        for key, value in method.model_dump(warnings=False).items():
            prepared = self.prepare_value(value, bot=bot, files=raw_files)
            if isinstance(prepared, str) and prepared:
                fields[key] = prepared

        files: list[RelayFile] = []
        for field_name, input_file in raw_files.items():
            chunks = bytearray()
            async for chunk in input_file.read(bot):
                chunks.extend(chunk)
            files.append(
                RelayFile(
                    field=field_name,
                    filename=input_file.filename or field_name,
                    data_b64=base64.b64encode(bytes(chunks)).decode("ascii"),
                )
            )
        return fields, files

    async def make_request(
        self,
        bot: Bot,
        method: TelegramMethod[TelegramType],
        timeout: int | None = None,
    ) -> TelegramType:
        fields, files = await self._serialize(bot, method)
        effective_timeout = float(self.timeout if timeout is None else timeout)
        try:
            result = await self._broker.enqueue(
                method=method.__api_method__,
                fields=fields,
                files=files,
                timeout=effective_timeout,
            )
        except TimeoutError:
            raise TelegramNetworkError(method=method, message="Remote relay timeout") from None

        if result.network_error is not None or result.status_code is None:
            message = result.network_error or "Remote relay returned no response"
            raise TelegramNetworkError(method=method, message=message)

        response = self.check_response(
            bot=bot,
            method=method,
            status_code=result.status_code,
            content=result.body,
        )
        return cast(TelegramType, response.result)

    async def stream_content(
        self,
        url: str,
        headers: dict[str, Any] | None = None,
        timeout: int = 30,
        chunk_size: int = 65536,
        raise_for_status: bool = True,
    ) -> AsyncGenerator[bytes, None]:
        raise NotImplementedError("RemoteTelegramSession не поддерживает скачивание файлов")
        yield b""  # pragma: no cover
