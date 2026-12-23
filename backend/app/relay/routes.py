"""Внутренние HTTP-ручки `/internal/*` для связи с удалённым Telegram-воркером."""

from __future__ import annotations

import asyncio
import hmac
import logging
from collections.abc import Awaitable, Callable
from typing import Any, cast

from aiohttp import web
from pydantic import ValidationError

from app.relay.broker import RelayBroker
from app.relay.models import OffsetOut, RelayResult, UpdateAck

logger = logging.getLogger(__name__)

MAX_INTERNAL_BODY = 20 * 1024 * 1024
_MAX_WAIT_SECONDS = 30.0

Handler = Callable[[web.Request], Awaitable[web.StreamResponse]]
FeedUpdate = Callable[[dict[str, Any]], Awaitable[None]]
GetOffset = Callable[[], int | None]

_TOKEN = web.AppKey("internal_token", bytes)
_BROKER = web.AppKey("relay_broker", RelayBroker)
_FEED_UPDATE: web.AppKey[FeedUpdate] = web.AppKey("feed_update")
_GET_OFFSET: web.AppKey[GetOffset] = web.AppKey("get_offset")
_UPDATE_LOCK = web.AppKey("update_lock", asyncio.Lock)


def _error(status: int, code: str, message: str) -> web.Response:
    return web.json_response({"error": code, "message": message}, status=status)


@web.middleware
async def _bearer_auth(request: web.Request, handler: Handler) -> web.StreamResponse:
    expected = request.app[_TOKEN]
    header = request.headers.get("Authorization", "")
    if not expected or not header.startswith("Bearer "):
        return _error(401, "unauthorized", "Нужен внутренний токен.")
    received = header.removeprefix("Bearer ").encode("utf-8")
    if not hmac.compare_digest(expected, received):
        return _error(401, "unauthorized", "Неверный внутренний токен.")
    return await handler(request)


async def _health(request: web.Request) -> web.Response:
    broker = request.app[_BROKER]
    return web.json_response({"ok": True, "pending": broker.pending_count})


async def _offset(request: web.Request) -> web.Response:
    value = request.app[_GET_OFFSET]()
    return web.json_response(OffsetOut(offset=value).model_dump(mode="json"))


async def _updates(request: web.Request) -> web.Response:
    try:
        raw: object = await request.json()
    except ValueError:
        return _error(400, "bad_request", "Ожидается JSON с обновлением Telegram.")
    if not isinstance(raw, dict):
        return _error(422, "invalid", "В обновлении Telegram отсутствует числовой update_id.")
    payload = cast("dict[str, Any]", raw)
    update_id: object = payload.get("update_id")
    if not isinstance(update_id, int) or isinstance(update_id, bool):
        return _error(422, "invalid", "В обновлении Telegram отсутствует числовой update_id.")

    feed = request.app[_FEED_UPDATE]
    async with request.app[_UPDATE_LOCK]:
        try:
            await feed(payload)
        except Exception:
            # Возвращаем 500, чтобы воркер не двигал offset; если UpdateOffset уже
            # записал его в SQLite, повтор просто пропустится без дубля.
            logger.exception("Сбой обработки обновления Telegram update_id=%s", update_id)
            return _error(500, "server", "Сбой обработки обновления.")
    return web.json_response(UpdateAck(ok=True).model_dump(mode="json"))


async def _next_call(request: web.Request) -> web.StreamResponse:
    raw_wait = request.query.get("wait", "25")
    try:
        wait = float(raw_wait)
    except ValueError:
        return _error(400, "bad_request", "Параметр wait должен быть числом.")
    wait = max(0.0, min(wait, _MAX_WAIT_SECONDS))

    broker = request.app[_BROKER]
    call = await broker.next_call(wait)
    if call is None:
        return web.Response(status=204)
    return web.json_response(call.model_dump(mode="json"))


async def _call_result(request: web.Request) -> web.Response:
    call_id = request.match_info["call_id"]
    try:
        raw = await request.read()
    except web.HTTPRequestEntityTooLarge:
        return _error(413, "too_large", "Ответ слишком большой.")
    try:
        result = RelayResult.model_validate_json(raw)
    except ValidationError:
        return _error(422, "invalid", "Неверный формат результата вызова.")

    if not request.app[_BROKER].complete(call_id, result):
        return _error(404, "not_found", "Вызов не найден или уже истёк.")
    return web.json_response(UpdateAck(ok=True).model_dump(mode="json"))


def build_internal_app(
    *,
    internal_token: str,
    broker: RelayBroker,
    get_offset: GetOffset,
    feed_update: FeedUpdate,
) -> web.Application:
    if not internal_token:
        raise ValueError("internal_token не может быть пустым")
    app = web.Application(middlewares=[_bearer_auth], client_max_size=MAX_INTERNAL_BODY)
    app[_TOKEN] = internal_token.encode("utf-8")
    app[_BROKER] = broker
    app[_GET_OFFSET] = get_offset
    app[_FEED_UPDATE] = feed_update
    app[_UPDATE_LOCK] = asyncio.Lock()
    app.router.add_get("/healthz", _health)
    app.router.add_get("/offset", _offset)
    app.router.add_post("/updates", _updates)
    app.router.add_get("/tg/next", _next_call)
    app.router.add_post("/tg/result/{call_id}", _call_result)
    return app
