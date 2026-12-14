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


def _clean_building(building: str | None) -> str | None:
    if not building:
        return None
    cleaned = " ".join(building.split())
    return cleaned or None


def _short_building(building: str | None) -> str | None:
    cleaned = _clean_building(building)
    if cleaned is None:
        return None
    short = re.sub(r"^корп\.?\s*", "", cleaned, flags=re.IGNORECASE).strip()
    return short or cleaned


def _building_key(building: str | None) -> str | None:
    short = _short_building(building)
    return short.casefold() if short is not None else None


def _main_building(days: Sequence[DayView]) -> tuple[str | None, bool]:
    """Returns `(main_key, show_all)`: `show_all=True` when two+ buildings tie for first."""
    counts: dict[str, int] = {}
    for day in days:
        for item in (*day.lessons, *day.retakes):
            key = _building_key(item.building)
            if key is not None:
                counts[key] = counts.get(key, 0) + 1
    if len(counts) <= 1:
        return None, False
    top = max(counts.values())
    leaders = [key for key, count in counts.items() if count == top]
    if len(leaders) == 1:
        return leaders[0], False
    return None, True


def _week_lesson(lesson: LessonView, *, inline_building: str | None) -> str:
    # Shortened here only: a week row has one line per lesson. The day picture wraps
    # the full title onto a second line, and there it reads better in full.
    exam = " exam" if lesson.is_exam else ""
    room = _esc(lesson.room_raw or "")
    has_b = " has-b" if inline_building else ""
    bld = f'<div class="b">{_esc(inline_building)}</div>' if inline_building else ""
    return (
        f'<div class="ln{exam}{has_b}">'
        f'<div class="t"><span class="s">{lesson.start}</span><span class="e">–{lesson.end}</span></div>'
        f'<div class="n">{_esc(texts.short_title(lesson.title))}</div>'
        f'{bld}<div class="k k-{lesson.tone}">{_esc(lesson.kind_short)}</div>'
        f'<div class="r">{room}</div></div>'
    )


def _week_retake(retake: RetakeView, *, inline_building: str | None) -> str:
    has_b = " has-b" if inline_building else ""
    bld = f'<div class="b">{_esc(inline_building)}</div>' if inline_building else ""
    return (
        f'<div class="ln retake{has_b}">'
        f'<div class="t"><span class="s">{retake.start}</span><span class="e">–{retake.end}</span></div>'
        f'<span class="tag retake">{_esc(texts.RETAKE_TAG)}</span>'
        f'<div class="n">{_esc(retake.short_title)}</div>'
        f'{bld}<div class="r">{_esc(retake.room_raw or "")}</div></div>'
    )


def _inline_building(building: str | None, *, main_key: str | None, show_all: bool) -> str | None:
    key = _building_key(building)
    if key is None:
        return None
    if show_all or (main_key is not None and key != main_key):
        return _short_building(building)
    return None


def _day_building_banner(day: DayView, *, main_key: str | None, show_all: bool) -> str | None:
    if not day.lessons or (main_key is None and not show_all):
        return None
    keys = [_building_key(lesson.building) for lesson in day.lessons]
    first_key = keys[0]
    if first_key is None or any(key != first_key for key in keys):
        return None
    if not show_all and first_key == main_key:
        return None
    return _clean_building(day.lessons[0].building)


def _week_row(day: DayView, *, main_key: str | None, show_all: bool) -> str:
    dow = texts.WEEKDAYS_SHORT[day.date.weekday()]
    date_label = texts.date_short(day.date)
    day_banner = _day_building_banner(day, main_key=main_key, show_all=show_all)
    if day.lessons:
        who = f'<div class="who"><div class="dow">{dow}</div><div class="dat">{date_label}</div></div>'
        banner_html = (
            f'<div class="day-bld"><span class="dot"></span>{_esc(day_banner)}</div>'
            if day_banner
            else ""
        )
        content = banner_html + "".join(
            _week_lesson(
                lesson,
                inline_building=None
                if day_banner
                else _inline_building(lesson.building, main_key=main_key, show_all=show_all),
            )
            for lesson in day.lessons
        )
    else:
        who = f'<div class="who"><div class="dow">{dow}</div></div>'
        unpub = " unpub" if day.coverage == "unpublished" else ""
        content = (
            f'<div class="none-line">'
            f'<div class="dat">{date_label}</div>'
            f'<div class="none{unpub}">{_empty_label(day)}</div></div>'
        )
    content += "".join(
        _week_retake(
            retake,
            inline_building=_inline_building(retake.building, main_key=main_key, show_all=show_all),
        )
        for retake in day.retakes
    )
    off = " off" if _is_day_off(day) else ""
    unpub_row = " unpub" if day.coverage == "unpublished" and not day.lessons else ""
    return f'<div class="row{off}{unpub_row}">{who}<div class="ls">{content}</div></div>'


def week_html(days: Sequence[DayView], header: Header, theme: Theme = "light") -> str:
    """The pinned "week" image: Monday to Saturday, one row per day."""
    assert len(days) == WEEK_DAYS
    total = sum(len(day.lessons) for day in days)
    first, last = days[0].date, days[-1].date
    main_key, show_all = _main_building(days)
    body = (
        '<div class="head week-head">'
        '<div class="head-left"><h1>Неделя</h1>'
        f'<div class="sub">{texts.range_long(first, last)}</div></div>'
        f'<div class="head-right"><div class="grp">{_esc(header.group)}</div>'
        f'<div class="hsub">{texts.lessons_count(total)}</div></div>'
        "</div>"
        f'<div class="days">{"".join(_week_row(day, main_key=main_key, show_all=show_all) for day in days)}</div>'
        f"{_footer(header)}"
    )
    return _page(body, height=0, gap=0, kind="week-frame", theme=theme)
