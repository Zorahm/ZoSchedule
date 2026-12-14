"""Days off are green on the week picture and in the day picture's strip; lesson kinds get a dot."""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import replace

from app import texts
from app.render import templates
from app.render.view import DayView, Header, build_days
from app.config import AppConfig
from app.db import connect
from app.snapshots import store
from tests.fakes import save_demo

GROUP = "ОККИПд-307"
TUESDAY = dt.date(2026, 9, 29)
MONDAY = dt.date(2026, 9, 28)
HEADER = Header(GROUP, TUESDAY)


def _week(config: AppConfig, *, published: bool = True) -> list[DayView]:
    save_demo(config, TUESDAY)
    with connect(config.db_path) as conn:
        latest = store.latest_ok(conn)
        assert latest is not None
        lessons = store.load_lessons(conn, latest.id)
    return build_days(lessons, latest if published else None, MONDAY, 6, group=GROUP)


def _rows(page: str) -> list[str]:
    return re.findall(r'<div class="row[^"]*"', page)


def test_days_off_are_marked_and_school_days_are_not(config: AppConfig) -> None:
    page = templates.week_html(_week(config), HEADER)
    # Mon–Wed and Sat have lessons; Thursday has only a retake and Friday nothing: both off.
    assert ["off" in row for row in _rows(page)] == [False, False, False, True, True, False]
    assert page.count(f'<div class="none">{texts.NO_LESSONS}</div>') == 2


def test_an_unpublished_day_is_not_marked_as_a_day_off(config: AppConfig) -> None:
    week = _week(config, published=False)
    assert all(day.coverage == "unpublished" for day in week)
    assert not any("off" in row for row in _rows(templates.week_html(week, HEADER)))


def test_every_lesson_carries_the_short_label_of_its_kind(config: AppConfig) -> None:
    page = templates.week_html(_week(config), HEADER)
    kinds = re.findall(r'<div class="n">([^<]*)</div><div class="k k-(\w+)">([^<]*)</div>', page)
    assert ("Математический анализ", "gray", "Лек") in kinds  # a lecture
    assert ("Веб-программирование", "blue", "Пр") in kinds  # practice
    assert ("Базы данных", "blue", "ЛР") in kinds  # a lab
    assert len(kinds) == 13  # every lesson of the week; retakes keep their own tag


def test_the_week_header_shows_range_and_group_without_count(config: AppConfig) -> None:
    page = templates.week_html(_week(config), HEADER)
    assert '<div class="sub">28 сентября – 3 октября</div>' in page
    assert '<div class="grp">ОККИПд-307</div>' in page
    assert '<div class="hsub">' not in page
    assert "13 пар" not in page


def test_single_building_week_omits_building_column(config: AppConfig) -> None:
    page = templates.week_html(_week(config), HEADER)
    body = page[page.index("<body>") :]
    assert '<div class="b">' not in body
    assert '<div class="day-bld">' not in body


def test_whole_day_in_other_building_shows_day_banner_only(config: AppConfig) -> None:
    week = _week(config)
    moved_day = week[1]
    updated_day = replace(
        moved_day,
        lessons=tuple(replace(lesson, building="корп. Алексеевская") for lesson in moved_day.lessons),
    )
    page = templates.week_html([week[0], updated_day, *week[2:]], HEADER)
    body = page[page.index("<body>") :]
    assert body.count('<div class="day-bld">') == 1
    assert "корп. Алексеевская" in body
    assert '<div class="b">' not in body


def test_mixed_buildings_in_day_marks_only_exception_lessons(config: AppConfig) -> None:
    week = _week(config)
    first_day = week[0]
    updated_first = replace(
        first_day,
        lessons=(
            replace(first_day.lessons[0], building="корп. Сокол"),
            replace(first_day.lessons[1], building="корп. Алексеевская"),
            *first_day.lessons[2:],
        ),
    )
    page = templates.week_html([updated_first, *week[1:]], HEADER)
    body = page[page.index("<body>") :]
    assert '<div class="day-bld">' not in body
    assert body.count('<div class="b">Алексеевская</div>') == 1
    assert '<div class="b">Сокол</div>' not in body


def test_fifty_fifty_building_tie_shows_all_buildings(config: AppConfig) -> None:
    week = _week(config)
    day0 = replace(
        week[0],
        lessons=(replace(week[0].lessons[0], building="корп. Сокол"),),
        retakes=(),
    )
    day1 = replace(
        week[1],
        lessons=(replace(week[1].lessons[0], building="корп. Алексеевская"),),
        retakes=(),
    )
    empty_days = [replace(day, lessons=(), retakes=()) for day in week[2:]]
    page = templates.week_html([day0, day1, *empty_days], HEADER)
    body = page[page.index("<body>") :]
    assert body.count('<div class="day-bld">') == 2


def test_a_week_without_lessons_has_no_count_either(config: AppConfig) -> None:
    empty = [replace(day, lessons=()) for day in _week(config)]
    page = templates.week_html(empty, HEADER)
    assert "0 пар" not in page
    assert '<div class="hsub">' not in page


def _chips(page: str) -> list[str]:
    return re.findall(r'<div class="chip([^"]*)"', page)


def test_the_day_pictures_strip_marks_days_off_too(config: AppConfig) -> None:
    week = _week(config)
    page = templates.day_html(week[1], week, HEADER)  # Tuesday
    # Tuesday is the pictured day; Thursday (only a retake) and Friday are off.
    assert [chip.strip() for chip in _chips(page)] == ["", "on", "", "off", "off", ""]


def test_the_pictured_day_stays_black_even_when_it_is_off(config: AppConfig) -> None:
    week = _week(config)
    page = templates.day_html(week[4], week, HEADER)  # Friday, a day off
    assert _chips(page)[4].strip() == "on"


def test_an_unpublished_day_is_not_green_in_the_strip(config: AppConfig) -> None:
    week = _week(config, published=False)
    page = templates.day_html(week[1], week, HEADER)
    assert "off" not in "".join(_chips(page))
    assert page.count(f'<div class="f">{texts.STRIP_UNPUBLISHED}</div>') == 6


def _captions(page: str) -> list[str]:
    return re.findall(r'<div class="f">([^<]*)</div>', page)


def test_the_strip_says_when_each_day_ends(config: AppConfig) -> None:
    week = _week(config)
    page = templates.day_html(week[1], week, HEADER)
    # Thursday has only a retake: for the group it is a day off, not "до 17:00".
    assert _captions(page) == ["до 13:40", "до 15:20", "до 15:20", "выходной", "выходной", "до 11:40"]


def _with_exam(week: list[DayView], index: int) -> list[DayView]:
    day = week[index]
    exam = replace(day.lessons[0], kind="Экзамен", tone="red", is_exam=True)
    return [*week[:index], replace(day, lessons=(exam, *day.lessons[1:])), *week[index + 1 :]]


def test_an_exam_day_is_marked_by_its_caption_only(config: AppConfig) -> None:
    week = _with_exam(_week(config), 2)  # Wednesday
    page = templates.day_html(week[1], week, HEADER)
    assert _chips(page)[2] == " ex"  # not filled: only the caption is red
    assert _captions(page)[2] == texts.STRIP_EXAM


def test_the_pictured_exam_day_is_black_and_keeps_its_caption(config: AppConfig) -> None:
    week = _with_exam(_week(config), 2)
    page = templates.day_html(week[2], week, HEADER)
    assert _chips(page)[2] == " on ex"
    assert _captions(page)[2] == texts.STRIP_EXAM
    assert page.count('<div class="card k-red exam">') == 1  # the exam card, pink
    assert '<div class="card retake k-red">' not in page  # a retake would be a plain card


def test_on_a_day_off_the_retake_comes_first_and_the_word_is_big(config: AppConfig) -> None:
    week = _week(config)
    page = templates.day_html(week[3], week, HEADER)  # Thursday: only a retake
    assert page.index('class="card retake') < page.index('class="empty off"')


def test_on_a_school_day_the_retake_still_follows_the_lessons(config: AppConfig) -> None:
    week = _week(config)
    page = templates.day_html(week[0], week, HEADER)  # Monday: lessons and a retake
    assert page.rindex('<div class="card k-') < page.index('class="card retake')


def test_not_published_does_not_get_the_big_day_off_word(config: AppConfig) -> None:
    week = _week(config, published=False)
    page = templates.day_html(week[4], week, HEADER)
    assert 'class="empty"' in page and 'class="empty off"' not in page
