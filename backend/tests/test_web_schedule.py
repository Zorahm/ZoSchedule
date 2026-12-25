"""Ручка расписания: открыта любому со своей подписью Telegram, староста узнаётся по флагу."""

from __future__ import annotations

import datetime as dt

from app.config import AppConfig
from tests.fakes import Clock, save_demo
from tests.test_web_api import HEADMAN, OWNER, STRANGER, TUE, FakeSender, auth, call, running


async def test_the_schedule_wants_a_signed_launch_but_not_a_headman(config: AppConfig, at: Clock) -> None:
    at(TUE, "10:00")
    save_demo(config, TUE)
    async with running(config, FakeSender()) as client:
        nothing, _ = await call(client, "GET", "/api/schedule")
        stranger, seen = await call(client, "GET", "/api/schedule", headers=auth(STRANGER))
        headman, head = await call(client, "GET", "/api/schedule", headers=auth(HEADMAN))
        owner, own = await call(client, "GET", "/api/schedule", headers=auth(OWNER))

    assert nothing == 401
    assert stranger == 200 and seen["headman"] is False and seen["trusted"] is False
    assert headman == 200 and head["headman"] is True and head["trusted"] is False
    assert owner == 200 and own["headman"] is True and own["trusted"] is True


async def test_days_tell_lessons_from_an_unpublished_date(config: AppConfig, at: Clock) -> None:
    at(TUE, "10:00")
    save_demo(config, TUE)
    far = TUE + dt.timedelta(days=200)
    async with running(config, FakeSender()) as client:
        _, body = await call(
            client, "GET", f"/api/schedule?from={TUE}&to={TUE + dt.timedelta(days=60)}", headers=auth(STRANGER),
        )
        _, later = await call(
            client, "GET", f"/api/schedule?from={far - dt.timedelta(days=1)}&to={far}", headers=auth(STRANGER)
        )

    today = body["days"][0]
    assert today["state"] == "lessons" and today["lessons"]
    assert {"start", "end", "title", "kind", "teacher", "room"} <= set(today["lessons"][0])
    assert "changes" not in today  # только актуальные пары
    assert today["lessons"][0]["building"] == "Сокол"  # полное название, как на картинках
    assert body["published_to"] is not None
    assert [day["state"] for day in later["days"]] == ["unpublished", "unpublished"]  # не «Выходной»


async def test_a_too_wide_or_backwards_range_is_a_400(config: AppConfig, at: Clock) -> None:
    at(TUE, "10:00")
    async with running(config, FakeSender()) as client:
        wide, _ = await call(
            client, "GET", f"/api/schedule?from={TUE}&to={TUE + dt.timedelta(days=90)}", headers=auth()
        )
        backwards, _ = await call(
            client, "GET", f"/api/schedule?from={TUE}&to={TUE - dt.timedelta(days=1)}", headers=auth()
        )
        far, _ = await call(
            client, "GET", f"/api/schedule?from={TUE + dt.timedelta(days=500)}&to={TUE + dt.timedelta(days=501)}",
            headers=auth(),
        )

    assert wide == backwards == far == 400


async def test_api_schedule_merges_same_slot_sport_seminar_and_zachet(
    config: AppConfig, at: Clock
) -> None:
    from app import moscow
    from app.models.domain import Lesson
    from app.snapshots.service import ScheduleService

    at(TUE, "10:00")
    starts = dt.datetime(TUE.year, TUE.month, TUE.day, 11, 50, tzinfo=moscow.MOSCOW)
    ends = dt.datetime(TUE.year, TUE.month, TUE.day, 13, 20, tzinfo=moscow.MOSCOW)
    seminar = Lesson(
        source_id="sport-sem",
        date=TUE,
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
        }
    )
    service = ScheduleService(config)
    service.prepare()
    service.store_lessons([seminar, zachet])

    async with running(config, FakeSender()) as client:
        status, body = await call(
            client, "GET", f"/api/schedule?from={TUE}&to={TUE}", headers=auth(STRANGER)
        )

    assert status == 200
    lessons = body["days"][0]["lessons"]
    assert len(lessons) == 1
    assert lessons[0]["kind"] == "Зачёт"
    assert lessons[0]["exam"] is True
    assert lessons[0]["teacher"] == "Шпилев Анатолий Сергеевич"
