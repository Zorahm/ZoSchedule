"""HTML for the two images: editorial paper aesthetic for day and week schedules.

Both frames have a minimum height and grow with content, so a day with six long
lessons is never clipped.
"""

from __future__ import annotations

import datetime as dt
import html
import re
from collections.abc import Sequence

from app import moscow, texts
from app.models.domain import RETAKE_KIND, weekday_ru
from app.render.fonts import font_css
from app.render.night import NIGHT_CSS
from app.render.styles import CSS, FIT_SCRIPT
from app.render.theme import Theme
from app.render.view import WEEK_DAYS, DayView, Header, LessonView, RetakeView


def _esc(value: str) -> str:
    return html.escape(value, quote=True)


def _page(body: str, *, height: int, gap: int, kind: str, theme: Theme) -> str:
    night = theme == "night"
    h_style = f"--h:{height}px;" if height > 0 else ""
    return (
        '<!doctype html><html lang="ru"><head><meta charset="utf-8">'
        f"<style>{font_css()}{CSS}{NIGHT_CSS if night else ''}</style></head>"
        f'<body><div class="frame {kind}{" night" if night else ""}" '
        f'style="{h_style}--gap:{gap}px">{body}</div>'
        f"<script>{FIT_SCRIPT}</script></body></html>"
    )


def _updated_label(updated: dt.datetime | dt.date) -> str:
    if isinstance(updated, dt.datetime):
        moment = moscow.to_moscow(updated)
        return f"{texts.date_long(moment.date())} {moment.year}, {moment:%H:%M}"
    return texts.date_long(updated)


def _footer(header: Header) -> str:
    return (
        '<div class="foot"><div class="logo">Z<span>\\</span>M</div>'
        f'<div class="upd">Обновлено {_updated_label(header.updated)}</div></div>'
    )


def _glue_short_words(title: str) -> str:
    """A one- or two-letter word ("и", "в", "по") stays with the next one instead of
    dangling at the end of a line."""
    return re.sub(r"(?<!\w)(\w{1,2}) (?=\w)", "\\1\u00a0", title)


def _title(title: str) -> str:
    """The card title; its short form rides along only when there is one."""
    short = texts.short_title(title)
    attr = f' data-short="{_esc(short)}"' if short and short != title else ""
    return f'<div class="title"{attr}>{_esc(_glue_short_words(title))}</div>'


def _meta(teacher: str | None) -> str:
    unknown = " unknown" if teacher is None else ""
    return f'<div class="meta{unknown}">{_esc(teacher or texts.TEACHER_UNKNOWN)}</div>'


def _place(room: str | None, building: str | None) -> str:
    """The right column: big room number over the building name."""
    parts: list[str] = []
    if room:
        parts.append(f'<div class="num">{_esc(room)}</div>')
    if building:
        parts.append(f'<div class="bld">{_esc(texts.BUILDING_TAG.format(building))}</div>')
    return f'<div class="place">{"".join(parts)}</div>'


def _card(lesson: LessonView) -> str:
    stream = (
        '<span class="stream">'
        + _esc(texts.STREAM_INLINE.format(", ".join(group.short for group in lesson.stream)))
        + "</span>"
        if lesson.stream
        else ""
    )
    exam = " exam" if lesson.is_exam else ""
    return (
        f'<div class="card k-{lesson.tone}{exam}">'
        f'<div class="time"><div class="s">{lesson.start}</div><div class="e">{lesson.end}</div>'
        f'<div class="pn">{lesson.number} пара</div></div>'
        '<div class="body">'
        f'<div class="tags"><span class="badge {lesson.tone}">{_esc(lesson.kind)}</span>{stream}</div>'
        f"{_title(lesson.title)}{_meta(lesson.teacher)}</div>"
        f"{_place(lesson.room_raw, lesson.building)}</div>"
    )


def _is_day_off(day: DayView) -> bool:
    """Published and free. An unpublished day is not: "not out yet" must not read as free."""
    return day.coverage == "published" and not day.lessons


def _chip_state(day: DayView, active: dt.date) -> tuple[str, str]:
    """Class and caption of a day in the strip.

    The pictured day is dark whatever it is: the strip says which day this is. An exam
    keeps its red caption there too, so it is not lost on the day itself."""
    exams = [lesson for lesson in day.lessons if lesson.is_exam]
    exam = bool(exams)
    if day.coverage == "unpublished":
        state, caption = " na", texts.STRIP_UNPUBLISHED
    elif exams:
        has_real_exam = any("экзамен" in lesson.kind.lower() for lesson in exams)
        state, caption = " ex", texts.STRIP_EXAM if has_real_exam else texts.STRIP_ZACHET
    elif day.lessons:
        state, caption = "", texts.STRIP_UNTIL.format(max(lesson.end for lesson in day.lessons))
    else:
        state, caption = " off", texts.STRIP_OFF
    if day.date == active:
        state = " on" + (" ex" if exam else "")
    return state, caption


def _strip(days: Sequence[DayView], active: dt.date) -> str:
    chips: list[str] = []
    for day in days:
        state, caption = _chip_state(day, active)
        chips.append(
            f'<div class="chip{state}"><div class="l">'
            f"<span>{texts.WEEKDAYS_SHORT[day.date.weekday()]}</span> <span>{day.date.day}</span></div>"
            f'<div class="f">{caption}</div></div>'
        )
    return f'<div class="strip">{"".join(chips)}</div>'


def _empty_label(day: DayView) -> str:
    return texts.NO_LESSONS if day.coverage == "published" else texts.NOT_PUBLISHED


def _day_empty(day: DayView) -> str:
    # Only a day off gets the big bold word: "not published" must not look like it.
    off = " off" if _is_day_off(day) else ""
    return f'<div class="empty{off}">{_empty_label(day)}</div>'


def _retake_card(retake: RetakeView) -> str:
    return (
        '<div class="card retake k-red">'
        f'<div class="time"><div class="s">{retake.start}</div><div class="e">{retake.end}</div></div>'
        '<div class="body">'
        f'<div class="tags"><span class="badge red retake-pill">{_esc(texts.kind_label(RETAKE_KIND))}</span></div>'
        f"{_title(retake.title)}{_meta(retake.teacher)}</div>"
        f"{_place(retake.room_raw, retake.building)}</div>"
    )


def day_html(
    day: DayView, week: Sequence[DayView], header: Header, theme: Theme = "light"
) -> str:
    """The "today" image. `week` supplies the Mon–Sat strip with `day` highlighted."""
    right_sub = (
        f'<div class="hsub">{texts.lessons_count(len(day.lessons))}, {day.span}</div>'
        if day.lessons and day.span
        else ""
    )
    retakes = "".join(_retake_card(retake) for retake in day.retakes)
    if day.lessons:
        content = "".join(_card(lesson) for lesson in day.lessons) + retakes
    else:
        content = retakes + _day_empty(day)  # on a free day the retake is the news: it goes first
    body = (
        '<div class="head day-head">'
        f'<div class="head-left"><h1>{weekday_ru(day.date)}</h1>'
        f'<div class="sub">{texts.date_long(day.date)}</div></div>'
        f'<div class="head-right"><div class="grp">{_esc(header.group)}</div>{right_sub}</div>'
        "</div>"
        f"{_strip(week, day.date)}"
        f'<div class="sheet">{content}</div>'
        f"{_footer(header)}"
    )
    return _page(body, height=0, gap=28, kind="day-frame", theme=theme)


def _week_lesson(lesson: LessonView) -> str:
    # Shortened here only: a week row has one line per lesson. The day picture wraps
    # the full title onto a second line, and there it reads better in full.
    exam = " exam" if lesson.is_exam else ""
    room = _esc(lesson.room_raw or "")
    return (
        f'<div class="ln{exam}">'
        f'<div class="t"><span class="s">{lesson.start}</span><span class="e">–{lesson.end}</span></div>'
        f'<div class="n">{_esc(texts.short_title(lesson.title))}</div>'
        f'<div class="k k-{lesson.tone}">{_esc(lesson.kind_short)}</div>'
        f'<div class="r">{room}</div></div>'
    )


def _week_retake(retake: RetakeView) -> str:
    return (
        '<div class="ln retake">'
        f'<div class="t"><span class="s">{retake.start}</span><span class="e">–{retake.end}</span></div>'
        f'<span class="tag retake">{_esc(texts.RETAKE_TAG)}</span>'
        f'<div class="n">{_esc(retake.short_title)}</div>'
        f'<div class="r">{_esc(retake.room_raw or "")}</div></div>'
    )


def _week_row(day: DayView, *, any_lessons: bool) -> str:
    dow = texts.WEEKDAYS_SHORT[day.date.weekday()]
    date_label = texts.date_short(day.date)
    if day.lessons:
        who = f'<div class="who"><div class="dow">{dow}</div><div class="dat">{date_label}</div></div>'
        content = "".join(_week_lesson(lesson) for lesson in day.lessons)
    else:
        who = f'<div class="who"><div class="dow">{dow}</div></div>'
        unpub = " unpub" if day.coverage == "unpublished" else ""
        content = (
            f'<div class="none-line">'
            f'<div class="dat">{date_label}</div>'
            f'<div class="none{unpub}">{_empty_label(day)}</div></div>'
        )
    content += "".join(_week_retake(retake) for retake in day.retakes)
    weight = len(day.lessons) + len(day.retakes) if day.lessons else (0 if any_lessons else 1)
    off = " off" if _is_day_off(day) else ""
    unpub_row = " unpub" if day.coverage == "unpublished" and not day.lessons else ""
    return (
        f'<div class="row{off}{unpub_row}" style="flex-grow:{weight}">'
        f"{who}<div class=\"ls\">{content}</div></div>"
    )


def week_html(days: Sequence[DayView], header: Header, theme: Theme = "light") -> str:
    """The pinned "week" image: Monday to Saturday, one row per day."""
    assert len(days) == WEEK_DAYS
    total = sum(len(day.lessons) for day in days)
    first, last = days[0].date, days[-1].date
    any_lessons = any(day.lessons for day in days)
    body = (
        '<div class="head week-head">'
        '<div class="head-left"><h1>Неделя</h1>'
        f'<div class="sub">{texts.range_long(first, last)}, {texts.lessons_count(total)}</div></div>'
        f'<div class="head-right"><div class="grp">{_esc(header.group)}</div></div>'
        "</div>"
        f'<div class="days">{"".join(_week_row(day, any_lessons=any_lessons) for day in days)}</div>'
        f"{_footer(header)}"
    )
    return _page(body, height=1600, gap=0, kind="week-frame", theme=theme)
