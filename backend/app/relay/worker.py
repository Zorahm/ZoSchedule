"""Лёгкий воркер для зарубежного сервера: общается с Telegram и сервером по HTTPS.

Не требует SQLite, Chromium и бизнес-логики бота. Соединения всегда исходящие:
к `api.telegram.org` напрямую и к `<remote_url>/internal/*` с Bearer-токеном.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
from pathlib import Path
from typing import Any, cast
from urllib.parse import urlsplit

import aiohttp
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator

from app.config import load_dotenv
from app.relay.models import OffsetOut, RelayCall, RelayResult

logger = logging.getLogger(__name__)

_DEFAULT_ENV_FILE = Path(__file__).resolve().parents[3] / ".env"
_ALLOWED_UPDATES = ["message", "my_chat_member"]


class WorkerConfig(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)

    bot_token: SecretStr
    internal_token: SecretStr
    remote_url: str
    api_base: str = "https://api.telegram.org"
    call_concurrency: int = Field(default=4, ge=1, le=16)
    poll_timeout: int = Field(default=25, ge=1, le=50)
    retry_seconds: float = Field(default=5.0, gt=0)

    @field_validator("bot_token")
    @classmethod
    def _bot_token_non_empty(cls, value: SecretStr) -> SecretStr:
        if not value.get_secret_value().strip():
            raise ValueError("ZOSCHEDULE_BOT_TOKEN не задан")
        return SecretStr(value.get_secret_value().strip())

    @field_validator("internal_token")
    @classmethod
    def _internal_token_length(cls, value: SecretStr) -> SecretStr:
        raw = value.get_secret_value().strip()
        if len(raw) < 16:
            raise ValueError("ZOSCHEDULE_INTERNAL_TOKEN должен быть не короче 16 символов")
        return SecretStr(raw)

    @field_validator("remote_url")
    @classmethod
    def _remote_url_https(cls, value: str) -> str:
        trimmed = value.strip().rstrip("/")
        parsed = urlsplit(trimmed)
        if parsed.scheme != "https" or not parsed.hostname:
            raise ValueError("ZOSCHEDULE_REMOTE_URL должен быть https-адресом сервера")
        return trimmed

    @field_validator("api_base")
    @classmethod
    def _api_base_valid(cls, value: str) -> str:
        trimmed = value.strip().rstrip("/")
        parsed = urlsplit(trimmed)
        if parsed.scheme not in ("https", "http") or not parsed.hostname:
            raise ValueError("ZOSCHEDULE_RELAY_API_BASE должен быть корректным URL")
        return trimmed


def load_worker_config() -> WorkerConfig:
    env_file = os.environ.get("ZOSCHEDULE_ENV_FILE")
    if env_file is None:
        load_dotenv(_DEFAULT_ENV_FILE)
    elif env_file:
        load_dotenv(Path(env_file))

    raw: dict[str, object] = {
        "bot_token": os.environ.get("ZOSCHEDULE_BOT_TOKEN", ""),
        "internal_token": os.environ.get("ZOSCHEDULE_INTERNAL_TOKEN", ""),
        "remote_url": os.environ.get("ZOSCHEDULE_REMOTE_URL", ""),
    }
    for env_name, field in (
        ("ZOSCHEDULE_RELAY_API_BASE", "api_base"),
        ("ZOSCHEDULE_RELAY_CONCURRENCY", "call_concurrency"),
        ("ZOSCHEDULE_RELAY_POLL_TIMEOUT", "poll_timeout"),
        ("ZOSCHEDULE_RELAY_RETRY_SECONDS", "retry_seconds"),
    ):
        value = os.environ.get(env_name)
        if value:
            raw[field] = value
    return WorkerConfig.model_validate(raw)


def redact_token(text: str, token: str) -> str:
    return text.replace(token, "<TOKEN>") if token else text


def _build_form(call: RelayCall) -> aiohttp.FormData:
    form = aiohttp.FormData(quote_fields=False)
    for key, value in call.fields.items():
        form.add_field(key, value)
    for file in call.files:
        form.add_field(
            file.field,
            base64.b64decode(file.data_b64),
            filename=file.filename,
        )
    return form


class RelayWorker:
    def __init__(self, config: WorkerConfig) -> None:
        self._config = config
        self._token = config.bot_token.get_secret_value()
        self._headers = {"Authorization": f"Bearer {config.internal_token.get_secret_value()}"}
        self._internal = f"{config.remote_url}/internal"
        self._tg_base = f"{config.api_base}/bot{self._token}"

    async def run(self) -> None:
        logger.info(
            "Telegram-воркер запущен: сервер %s, параллельных вызовов: %d",
            self._config.remote_url,
            self._config.call_concurrency,
        )
        async with (
            aiohttp.ClientSession(headers=self._headers) as server_http,
            aiohttp.ClientSession() as tg_http,
        ):
            tasks = [self._updates_loop(server_http, tg_http)]
            tasks.extend(
                self._calls_loop(server_http, tg_http, worker_index=index)
                for index in range(self._config.call_concurrency)
            )
            await asyncio.gather(*tasks)

    async def _fetch_offset(self, server_http: aiohttp.ClientSession) -> tuple[bool, int | None]:
        try:
            async with server_http.get(
                f"{self._internal}/offset",
                timeout=aiohttp.ClientTimeout(total=15),
            ) as resp:
                if resp.status != 200:
                    logger.warning("Не удалось получить offset с сервера: HTTP %d", resp.status)
                    return False, None
                data = OffsetOut.model_validate_json(await resp.read())
                return True, data.offset
        except (TimeoutError, aiohttp.ClientError, ValueError) as error:
            logger.warning("Сервер недоступен при чтении offset: %s", error)
            return False, None

    async def _post_update(
        self, server_http: aiohttp.ClientSession, update: dict[str, Any]
    ) -> bool:
        try:
            async with server_http.post(
                f"{self._internal}/updates",
                json=update,
                timeout=aiohttp.ClientTimeout(total=90),
            ) as resp:
                if resp.status == 200:
                    return True
                logger.warning(
                    "Сервер отверг update_id=%s: HTTP %d", update.get("update_id"), resp.status
                )
                return False
        except (TimeoutError, aiohttp.ClientError) as error:
            logger.warning(
                "Не удалось передать update_id=%s серверу: %s", update.get("update_id"), error
            )
            return False

    async def _deliver_update(
        self, server_http: aiohttp.ClientSession, update: dict[str, Any]
    ) -> None:
        while not await self._post_update(server_http, update):
            await asyncio.sleep(self._config.retry_seconds)

    async def _updates_loop(
        self, server_http: aiohttp.ClientSession, tg_http: aiohttp.ClientSession
    ) -> None:
        offset: int | None = None
        offset_loaded = False
        while True:
            if not offset_loaded:
                ok, loaded = await self._fetch_offset(server_http)
                if not ok:
                    await asyncio.sleep(self._config.retry_seconds)
                    continue
                offset = loaded
                offset_loaded = True
                logger.info("Стартовый offset получен с сервера: %s", offset)

            payload: dict[str, object] = {
                "timeout": self._config.poll_timeout,
                "allowed_updates": _ALLOWED_UPDATES,
            }
            if offset is not None:
                payload["offset"] = offset
            try:
                async with tg_http.post(
                    f"{self._tg_base}/getUpdates",
                    json=payload,
                    timeout=aiohttp.ClientTimeout(total=self._config.poll_timeout + 15),
                ) as resp:
                    status = resp.status
                    raw_text = await resp.text()
                body: object = json.loads(raw_text)
            except (TimeoutError, aiohttp.ClientError, ValueError) as error:
                logger.warning("Ошибка getUpdates: %s", redact_token(str(error), self._token))
                await asyncio.sleep(self._config.retry_seconds)
                continue

            if status == 409:
                logger.error("Конфликт 409: с этим токеном запущен другой бот")
                await asyncio.sleep(self._config.retry_seconds)
                continue
            body_dict = cast("dict[str, Any]", body) if isinstance(body, dict) else None
            if status != 200 or body_dict is None or not body_dict.get("ok"):
                logger.warning(
                    "Telegram getUpdates вернул HTTP %d: %s",
                    status,
                    redact_token(raw_text, self._token)[:200],
                )
                await asyncio.sleep(self._config.retry_seconds)
                continue

            updates: object = body_dict.get("result")
            if not isinstance(updates, list):
                continue
            for raw_item in cast("list[object]", updates):
                if not isinstance(raw_item, dict):
                    continue
                item = cast("dict[str, Any]", raw_item)
                update_id: object = item.get("update_id")
                if not isinstance(update_id, int) or isinstance(update_id, bool):
                    continue
                await self._deliver_update(server_http, item)
                offset = update_id + 1

    async def _execute_call(
        self, tg_http: aiohttp.ClientSession, call: RelayCall
    ) -> RelayResult:
        timeout = max(5.0, min(call.timeout, 120.0))
        try:
            async with tg_http.post(
                f"{self._tg_base}/{call.method}",
                data=_build_form(call),
                timeout=aiohttp.ClientTimeout(total=timeout),
            ) as resp:
                return RelayResult(status_code=resp.status, body=await resp.text())
        except TimeoutError:
            return RelayResult(network_error="Request timeout error")
        except aiohttp.ClientError as error:
            return RelayResult(
                network_error=redact_token(f"{type(error).__name__}: {error}", self._token)
            )

    async def _calls_loop(
        self,
        server_http: aiohttp.ClientSession,
        tg_http: aiohttp.ClientSession,
        *,
        worker_index: int,
    ) -> None:
        wait = self._config.poll_timeout
        while True:
            try:
                async with server_http.get(
                    f"{self._internal}/tg/next",
                    params={"wait": str(wait)},
                    timeout=aiohttp.ClientTimeout(total=wait + 15),
                ) as resp:
                    if resp.status == 204:
                        continue
                    if resp.status != 200:
                        logger.warning(
                            "Воркер %d: сервер вернул HTTP %d на /tg/next",
                            worker_index,
                            resp.status,
                        )
                        await asyncio.sleep(self._config.retry_seconds)
                        continue
                    call = RelayCall.model_validate_json(await resp.read())
            except (TimeoutError, aiohttp.ClientError, ValueError) as error:
                logger.warning("Воркер %d: сбой /tg/next: %s", worker_index, error)
                await asyncio.sleep(self._config.retry_seconds)
                continue

            result = await self._execute_call(tg_http, call)
            try:
                async with server_http.post(
                    f"{self._internal}/tg/result/{call.id}",
                    json=result.model_dump(mode="json"),
                    timeout=aiohttp.ClientTimeout(total=15),
                ) as resp:
                    if resp.status == 404:
                        logger.debug("Вызов %s (%s) уже истёк на сервере", call.id, call.method)
                    elif resp.status != 200:
                        logger.warning(
                            "Не удалось вернуть результат вызова %s: HTTP %d",
                            call.method,
                            resp.status,
                        )
            except (TimeoutError, aiohttp.ClientError) as error:
                logger.warning("Ошибка отправки результата %s: %s", call.method, error)
