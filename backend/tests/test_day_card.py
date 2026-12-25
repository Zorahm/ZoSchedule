"""The "today" picture: colour badges, the pair number by the time, the room column."""

from __future__ import annotations

import datetime as dt

import pytest
from pydantic import SecretStr

from app.bot.dev import demo
from app.render.pictures import PictureBuilder
from app.render.renderer import find_browser, prepare_page
from app.render.styles import TITLE_MAX_LINES, WIDTH
from app.render.view import kind_tone
from app.config import AppConfig, BotConfig
from app.snapshots.service import ScheduleService
from tests.fakes import Clock, FakeRenderer

SUNDAY = dt.date(2026, 9, 27)
MONDAY = dt.date(2026, 9, 28)
TUESDAY = dt.date(2026, 9, 29)


@pytest.fixture
def bot_config(config: AppConfig) -> AppConfig:
    bot = BotConfig(token=SecretStr("4242:TEST"), chat_id="-100500")
    return config.model_copy(update={"bot": bot})


async def _body(config: AppConfig, day: dt.date) -> str:
    service = ScheduleService(config)
    service.prepare()
    service.store_lessons(demo.build_schedule(SUNDAY))
    picture = await PictureBuilder(config, FakeRenderer()).today(day)
    assert picture is not None
    page = picture.png.decode("utf-8")
    return page[page.index("<body>") :]  # the fonts in <style> are base64


@pytest.mark.parametrize(
    ("kind", "tone"),
    [
        ("лекция", "gray"),
        ("Лекция", "gray"),
        ("семинар", "blue"),
        ("лабораторный практикум", "blue"),
        ("практическое занятие", "blue"),
        ("экзамен", "red"),
        ("зачёт", "red"),
        ("зачет", "red"),
        ("зачет с оценкой", "red"),
        ("пересдача", "red"),
        ("консультация", "gray"),
        ("что-то новое", "gray"),
    ],
)
def test_the_badge_colour_follows_the_kind(kind: str, tone: str) -> None:
    assert kind_tone(kind) == tone


async def test_zachet_merges_with_same_slot_regular_lesson(
    bot_config: AppConfig, at: Clock
) -> None:
    """Одновременные пара и зачёт по одному предмету сливаются в один «Зачёт»."""
    from app.models.domain import SnapshotMeta
    from app.render import templates
    from app.render.view import Header, build_days

    at(TUESDAY)
    base = demo.build_schedule(SUNDAY)
    tuesday_first = next(item for item in base if item.date == TUESDAY)
    zachet = tuesday_first.model_copy(
        update={
            "source_id": "zachet-dup",
            "kind": "зачет с оценкой",
            "badge": "ЗАЧ",
            "teacher": None,
        }
    )
    lessons = [*base, zachet]
    meta = SnapshotMeta(
        id=1,
        taken_at=dt.datetime(2026, 9, 27, 9, 0, tzinfo=tuesday_first.starts_at.tzinfo),
        status="ok",
        covered_from=MONDAY,
        covered_to=MONDAY + dt.timedelta(days=13),
    )
    days = build_days(lessons, meta, MONDAY, 6, group="ОККИПд-307")
    tuesday = days[1]
    assert len(tuesday.lessons) == 4  # not 5: merged into 1 slot
    assert tuesday.lessons[0].kind == "Зачёт"
    assert tuesday.lessons[0].tone == "red"
    assert tuesday.lessons[0].is_exam is True
    assert tuesday.lessons[0].teacher == tuesday_first.teacher  # kept from regular lesson
    day_page = templates.day_html(tuesday, days, Header("ОККИПд-307", TUESDAY))
    assert '<div class="f">зачёт</div>' in day_page
    assert '<div class="card k-red exam">' in day_page


def test_sport_variant_titles_merge_with_same_slot_zachet_but_other_subjects_stay() -> None:
    from app import moscow
    from app.models.domain import Lesson, merge_slot_exams

    day = dt.date(2026, 12, 22)
    starts = dt.datetime(2026, 12, 22, 11, 50, tzinfo=moscow.MOSCOW)
    ends = dt.datetime(2026, 12, 22, 13, 20, tzinfo=moscow.MOSCOW)
    seminar = Lesson(
        source_id="sport-sem",
        date=day,
        starts_at=starts,
        ends_at=ends,
        time_label="11:50-13:20",
        discipline="Физическая культура и спорт",
        discipline_id=None,
        kind="семинар",
        badge="СЕМ",
        room="Зал",
        building="Сокол",
        building_short="Л-к.1",
        teacher="Шпилев Анатолий Сергеевич",
        stream=(),
        dedup_index=0,
        position=1,
    )
    zachet = seminar.model_copy(
        update={
            "source_id": "sport-zach",
            "discipline": "Физическая культура/ Адаптивная физическая культура",
            "kind": "зачёт",
            "badge": "ЗАЧ",
            "teacher": None,
            "room": None,
            "starts_at": starts.replace(second=5),
        }
    )
    other = seminar.model_copy(
        update={
            "source_id": "db-zach",
            "discipline": "Базы данных",
            "kind": "зачёт",
            "badge": "ЗАЧ",
        }
    )
    merged = merge_slot_exams([seminar, zachet, other])
    assert len(merged) == 2
    assert merged[0].is_exam and merged[0].teacher == "Шпилев Анатолий Сергеевич" and merged[0].room == "Зал"
    assert merged[1].discipline == "Базы данных"


async def test_each_card_carries_a_badge_in_its_colour(bot_config: AppConfig, at: Clock) -> None:
    at(TUESDAY)
    body = await _body(bot_config, TUESDAY)  # lab, practice, lecture, lecture

    assert body.count('<span class="badge blue">') == 2
    assert body.count('<span class="badge gray">') == 2
    assert '<span class="badge blue">ЛР</span>' in body
    assert '<span class="badge gray">Лекция</span>' in body


async def test_the_pair_number_sits_under_the_time_not_among_the_tags(
    bot_config: AppConfig, at: Clock
) -> None:
    at(TUESDAY)
    body = await _body(bot_config, TUESDAY)

    assert '<div class="s">08:30</div><div class="e">10:00</div><div class="pn">1 пара</div>' in body
    assert '<div class="tags"><span>' not in body  # no longer the first thing in the tags


async def test_footer_shows_full_updated_timestamp_on_week_and_day(
    bot_config: AppConfig, at: Clock
) -> None:
    at(TUESDAY, "14:37")
    service = ScheduleService(bot_config)
    service.prepare()
    service.store_lessons(demo.build_schedule(SUNDAY))
    builder = PictureBuilder(bot_config, FakeRenderer())

    day_pic = await builder.today(TUESDAY)
    week_pic = await builder.week(MONDAY)
    assert day_pic is not None and week_pic is not None
    assert "Обновлено 29 сентября 2026, 14:37" in day_pic.png.decode("utf-8")
    assert "Обновлено 29 сентября 2026, 14:37" in week_pic.png.decode("utf-8")


async def test_the_room_column_is_the_number_over_the_building(
    bot_config: AppConfig, at: Clock
) -> None:
    at(TUESDAY)
    body = await _body(bot_config, TUESDAY)

    assert (
        '<div class="place"><div class="num">118</div>'
        '<div class="bld">корп. Сокол</div></div>'
    ) in body
    assert "📍" not in body and "<svg" not in body  # no place icon


async def test_a_gym_is_not_called_an_auditorium(bot_config: AppConfig, at: Clock) -> None:
    at(MONDAY)
    body = await _body(bot_config, MONDAY)

    assert '<div class="place"><div class="num">Зал</div>' in body


async def test_the_teacher_stays_on_the_card_and_the_room_leaves_its_line(
    bot_config: AppConfig, at: Clock
) -> None:
    at(TUESDAY)
    body = await _body(bot_config, TUESDAY)

    assert '<div class="meta">Смирнов А. В.</div>' in body  # just the teacher now
    assert "ауд. " not in body


async def test_the_stream_note_appears_inline_only_with_a_shared_pair(
    bot_config: AppConfig, at: Clock
) -> None:
    at(TUESDAY)
    with_stream = await _body(bot_config, TUESDAY)  # two lectures shared with 306
    at(dt.date(2026, 9, 30))
    without = await _body(bot_config, dt.date(2026, 9, 30))  # no shared pair

    assert '<span class="stream">вместе с гр. 306</span>' in with_stream
    assert "вместе с гр." not in without and 'class="stream"' not in without


# -- long titles ----------------------------------------------------------------------------


async def test_a_title_carries_its_short_form_only_when_it_has_one(
    bot_config: AppConfig, at: Clock
) -> None:
    at(TUESDAY)
    body = await _body(bot_config, TUESDAY)

    # The full title is what shows; the short one waits in the attribute for a card that is too small.
    assert (
        '<div class="title" data-short="Иностранный язык">'
        "Иностранный язык в профессиональной деятельности</div>"
    ) in body
    assert '<div class="title">Математический анализ</div>' in body  # nothing to shorten


@pytest.mark.skipif(find_browser() is None, reason="нет установленного Chrome/Edge")
async def test_in_a_real_browser_only_a_title_that_does_not_fit_is_shortened(
    bot_config: AppConfig, at: Clock
) -> None:
    from playwright.async_api import async_playwright

    at(TUESDAY)
    service = ScheduleService(bot_config)
    service.prepare()
    service.store_lessons(demo.build_schedule(SUNDAY))
    picture = await PictureBuilder(bot_config, FakeRenderer()).today(TUESDAY)
    assert picture is not None
    html = picture.png.decode("utf-8")  # the fake renderer hands the page back

    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(executable_path=str(find_browser()))
        try:
            page = await browser.new_page(viewport={"width": WIDTH, "height": 800})
            await prepare_page(page, html)
            titles: list[tuple[str, str, float, float]] = await page.evaluate(
                """Array.from(document.querySelectorAll('.card .title')).map(
                    e => [e.textContent, e.dataset.short || '',
                          e.getBoundingClientRect().height,
                          parseFloat(getComputedStyle(e).lineHeight)])"""
            )
        finally:
            await browser.close()

    shown = [text for text, *_ in titles]
    assert "Иностранный язык" in shown  # three lines in full: shortened
    assert "Иностранный язык в профессиональной деятельности" not in shown
    assert "Математический анализ" in shown  # fits: untouched
    for text, short, height, line in titles:
        if short and text != short:
            assert height <= line * TITLE_MAX_LINES + 1  # kept in full, so it really fits
