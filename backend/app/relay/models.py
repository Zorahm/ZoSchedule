"""Контракт внутреннего HTTP-протокола между сервером и Telegram-воркером."""

from __future__ import annotations

from pydantic import BaseModel, Field


class RelayFile(BaseModel):
    """Вложение запроса к Telegram Bot API, переданное в base64."""

    field: str
    filename: str
    data_b64: str


class RelayCall(BaseModel):
    """Один исходящий вызов метода Telegram Bot API."""

    id: str
    method: str
    fields: dict[str, str] = Field(default_factory=dict)
    files: list[RelayFile] = Field(default_factory=list[RelayFile])
    timeout: float = Field(default=60.0, gt=0)


class RelayResult(BaseModel):
    """Сырой HTTP-ответ Telegram либо текст сетевой ошибки на стороне воркера."""

    status_code: int | None = None
    body: str = ""
    network_error: str | None = None


class OffsetOut(BaseModel):
    offset: int | None


class UpdateAck(BaseModel):
    ok: bool = True
