"""Доменные типы: пара и метаданные снимка."""

from __future__ import annotations

import datetime as dt
import re
from collections import defaultdict
from collections.abc import Sequence
from typing import Literal, TypeAlias

from pydantic import BaseModel

_SlotKey: TypeAlias = tuple[dt.date, dt.datetime, dt.datetime, str]

SnapshotStatus = Literal["ok", "failed"]

SnapshotSource = Literal["site", "import"]
"""Откуда снимок.

``site`` — прогон парсера, ``import`` — выгрузка из ЛМС, залитая вручную.
Диффы считаются внутри источника: сравнение выгрузки с ответом сайта выдало бы
полную отмену расписания и полное же добавление заново.
"""

EXAM_KINDS = frozenset({"зачет", "зачет с оценкой", "дифференцированный зачет", "экзамен"})

RETAKE_KIND = "пересдача"
"""Сайт помечает пересдачу типом занятия, как лекцию или зачёт."""

_WEEKDAYS_RU = (
    "Понедельник",
    "Вторник",
    "Среда",
    "Четверг",
    "Пятница",
    "Суббота",
    "Воскресенье",
)


def weekday_ru(day: dt.date) -> str:
    """День недели по дате.

    Считаем сами, а не берём ``dayOfWeek`` из ответа сайта: для дат вне
    опубликованного диапазона дня в ответе нет, а подписать его надо.
    """
    return _WEEKDAYS_RU[day.weekday()]


class Lesson(BaseModel):
    """Одна пара из снимка, уже нормализованная."""

    source_id: str | None
    date: dt.date
    starts_at: dt.datetime
    ends_at: dt.datetime
    time_label: str
    discipline: str
    discipline_id: str | None
    kind: str
    badge: str
    room: str | None
    building: str | None
    building_short: str | None
    teacher: str | None
    stream: tuple[str, ...] = ()
    """Чужие группы на этой же паре: поточная лекция читается сразу двум.

    Пустой кортеж — пара только для нас.
    """
    dedup_index: int
    position: int
    """Порядковый номер пары внутри дня.

    В API номера пары нет — восстанавливаем сортировкой по времени начала.
    Для ключа диффа не годится (сдвинется у всех при вставке пары в начало
    дня), поэтому используется только для подписи.
    """

    @property
    def is_exam(self) -> bool:
        return self.kind.strip().lower().replace("ё", "е") in EXAM_KINDS

    @property
    def is_retake(self) -> bool:
        """Пересдача идёт для должников, не для группы: в её пары и выходные она не входит."""
        return self.kind.strip().lower() == RETAKE_KIND

    @property
    def slot(self) -> str:
        """Метка слота для группировки подгрупп: одинакова у пар в одно время."""
        return self.starts_at.strftime("%H:%M")


class SnapshotMeta(BaseModel):
    """Шапка снимка без содержимого."""

    id: int
    taken_at: dt.datetime
    status: SnapshotStatus
    source: SnapshotSource = "site"
    error: str | None = None
    covered_from: dt.date | None = None
    covered_to: dt.date | None = None
    lesson_count: int = 0

    def covers(self, day: dt.date) -> bool:
        """Опубликован ли этот день на сайте на момент снимка.

        Отличает «пар нет» от «данных ещё нет»: дата внутри диапазона без пар —
        выходной, дата вне диапазона — расписание ещё не выложили.
        """
        if self.covered_from is None or self.covered_to is None:
            return False
        return self.covered_from <= day <= self.covered_to


# МТИ иногда называет один и тот же предмет по-разному на обычной паре и на зачёте
# (например, «Физическая культура и спорт» и «Физическая культура/ Адаптивная физическая культура»).
# Правила держим здесь, а не импортируем из texts.py: texts сам импортирует models.
_SUBJECT_STRIP: tuple[re.Pattern[str], ...] = (
    re.compile(r"\s*\|.*$"),
    re.compile(r"\s*\([^)]*\)"),
)
_SUBJECT_ALIASES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"^иностранный язык\b.*$"), "иностранный язык"),
    (re.compile(r"^дискретная математика\b.*$"), "дискретная математика"),
    (re.compile(r"^теория вероятностей\b.*$"), "теория вероятностей"),
    (re.compile(r"^(?:адаптивная\s+)?физическая культура\b.*$"), "физическая культура"),
)


def _fold_title(value: str) -> str:
    return " ".join(value.replace("\u00a0", " ").strip().lower().replace("ё", "е").split())


def _subject_key(value: str) -> str:
    result = _fold_title(value)
    for pattern in _SUBJECT_STRIP:
        result = pattern.sub("", result)
    result = " ".join(result.split())
    for pattern, canonical in _SUBJECT_ALIASES:
        result = pattern.sub(canonical, result)
    return result


def _slot_key(lesson: Lesson) -> _SlotKey:
    return (
        lesson.date,
        lesson.starts_at.replace(second=0, microsecond=0),
        lesson.ends_at.replace(second=0, microsecond=0),
        _subject_key(lesson.discipline),
    )


def _merged_exam(exam: Lesson, regulars: Sequence[Lesson]) -> Lesson:
    """Добирает из дублирующей обычной пары поля, если на зачёте их не указали."""
    teacher = exam.teacher or next((r.teacher for r in regulars if r.teacher), None)
    room = exam.room or next((r.room for r in regulars if r.room), None)
    building = exam.building or next((r.building for r in regulars if r.building), None)
    building_short = exam.building_short or next(
        (r.building_short for r in regulars if r.building_short), None
    )
    stream = exam.stream or next((r.stream for r in regulars if r.stream), ())
    return exam.model_copy(
        update={
            "teacher": teacher,
            "room": room,
            "building": building,
            "building_short": building_short,
            "stream": stream,
        }
    )


def merge_slot_exams(lessons: Sequence[Lesson]) -> list[Lesson]:
    """Схлопывает пару с одновременным зачётом/экзаменом по тому же предмету в одну запись.

    Сайт МТИ ставит «зачет с оценкой» поверх существующего семинара или ЛР в тот же
    слот времени и по тому же предмету. Разные предметы в одном слоте не трогаем.
    """
    grouped: defaultdict[_SlotKey, list[Lesson]] = defaultdict(list)
    for lesson in lessons:
        if not lesson.is_retake:
            grouped[_slot_key(lesson)].append(lesson)

    result: list[Lesson] = []
    emitted: set[_SlotKey] = set()
    for lesson in lessons:
        if lesson.is_retake:
            result.append(lesson)
            continue
        key = _slot_key(lesson)
        group = grouped[key]
        exams = [item for item in group if item.is_exam]
        regulars = [item for item in group if not item.is_exam]
        if exams and regulars:
            if key not in emitted:
                emitted.add(key)
                result.extend(_merged_exam(exam, regulars) for exam in exams)
        else:
            result.append(lesson)
    return result
