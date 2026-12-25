"""Диффы на паре подготовленных снимков — главная логика приложения."""

from __future__ import annotations

import datetime as dt

from app.models.changes import AddedDraft, CancelledDraft, MovedDraft, TeacherChangedDraft
from app.models.domain import Lesson
from app.snapshots.diff import diff


def test_detects_exactly_the_five_expected_events(
    lessons_a: list[Lesson], lessons_b: list[Lesson]
) -> None:
    drafts = diff(lessons_a, lessons_b)
    assert sorted(draft.kind for draft in drafts) == [
        "added",
        "cancelled",
        "moved",
        "moved",
        "teacher_changed",
    ]


def test_moved_carries_both_old_and_new(lessons_a: list[Lesson], lessons_b: list[Lesson]) -> None:
    """«Перенесена» без «откуда» бесполезна — лента изменений ради этого и есть."""
    moved = next(
        draft
        for draft in diff(lessons_a, lessons_b)
        if isinstance(draft, MovedDraft) and draft.discipline == "Инженерная графика"
    )
    assert (moved.from_time, moved.to_time) == ("15:30-17:00", "13:50-15:20")
    assert (moved.from_room, moved.to_room) == ("305", "112")


def test_room_change_keeps_time_and_reports_both_rooms(
    lessons_a: list[Lesson], lessons_b: list[Lesson]
) -> None:
    moved = next(
        draft
        for draft in diff(lessons_a, lessons_b)
        if isinstance(draft, MovedDraft) and draft.discipline == "Иностранный язык"
    )
    assert (moved.from_room, moved.to_room) == ("310", "311")
    assert moved.from_time == moved.to_time


def test_teacher_appearing_is_a_change_not_an_addition(
    lessons_a: list[Lesson], lessons_b: list[Lesson]
) -> None:
    changed = next(
        draft for draft in diff(lessons_a, lessons_b) if isinstance(draft, TeacherChangedDraft)
    )
    assert changed.discipline == "Дискретная математика"
    assert changed.from_teacher is None
    assert changed.to_teacher == "Синицына Т. В."


def test_cancelled_and_added(lessons_a: list[Lesson], lessons_b: list[Lesson]) -> None:
    drafts = diff(lessons_a, lessons_b)
    cancelled = next(draft for draft in drafts if isinstance(draft, CancelledDraft))
    added = next(draft for draft in drafts if isinstance(draft, AddedDraft))

    assert cancelled.discipline == "Архитектура компьютерных систем"
    assert cancelled.date == dt.date(2026, 9, 8)
    assert added.discipline == "Физическая культура"
    assert added.teacher is None


def test_days_outside_the_overlap_produce_nothing(
    lessons_a: list[Lesson], lessons_b: list[Lesson]
) -> None:
    """Сдвиг горизонта публикации — не изменение расписания.

    04.09 есть только в старом снимке, 09.09 — только в новом. Ни «отменили»,
    ни «добавили» тут быть не должно.
    """
    drafts = diff(lessons_a, lessons_b)
    touched = {draft.date for draft in drafts}
    assert dt.date(2026, 9, 4) not in touched
    assert dt.date(2026, 9, 9) not in touched


def test_identical_snapshots_have_no_changes(lessons_a: list[Lesson]) -> None:
    assert diff(lessons_a, lessons_a) == []


def test_empty_snapshot_does_not_cancel_everything(lessons_a: list[Lesson]) -> None:
    """Пустой ответ сайта не должен читаться как отмена всех пар семестра."""
    assert diff(lessons_a, []) == []
    assert diff([], lessons_a) == []


def test_regenerated_ids_still_match_by_discipline(
    lessons_a: list[Lesson], lessons_b: list[Lesson]
) -> None:
    """Если сайт перевыдал id, дифф обязан удержать пары через запасной ключ."""
    renumbered = [lesson.model_copy(update={"source_id": f"new-{index}"}) for index, lesson in enumerate(lessons_b)]
    drafts = diff(lessons_a, renumbered)
    assert sorted(draft.kind for draft in drafts) == [
        "added",
        "cancelled",
        "moved",
        "moved",
        "teacher_changed",
    ]


def test_events_are_sorted_by_date_then_time(
    lessons_a: list[Lesson], lessons_b: list[Lesson]
) -> None:
    drafts = diff(lessons_a, lessons_b)
    dates = [draft.date for draft in drafts]
    assert dates == sorted(dates)


def test_lesson_with_same_id_moved_to_another_date_is_cancelled_and_added(
    lessons_a: list[Lesson],
) -> None:
    """Перенос с тем же id на другой день при том же времени и аудитории не даёт пустой Moved."""
    target = lessons_a[1]  # 2026-09-07 08:30-10:00, ауд. 208
    new_day = dt.date(2026, 9, 8)
    moved = target.model_copy(
        update={
            "date": new_day,
            "starts_at": target.starts_at.replace(day=new_day.day),
            "ends_at": target.ends_at.replace(day=new_day.day),
        }
    )
    after = [l for l in lessons_a if l is not target] + [moved]
    drafts = diff(lessons_a, after)
    assert [(d.kind, d.date) for d in drafts] == [
        ("cancelled", target.date),
        ("added", new_day),
    ]


def test_subminute_or_whitespace_differences_do_not_produce_empty_moves(
    lessons_a: list[Lesson],
) -> None:
    """Разница только в секундах/пробелах не плодит пустой Moved или TeacherChanged."""
    tweaked = [
        lessons_a[0].model_copy(
            update={
                "starts_at": lessons_a[0].starts_at.replace(second=15),
                "room": f" {lessons_a[0].room} ",
                "building": f" {lessons_a[0].building} " if lessons_a[0].building else None,
                "teacher": f" {lessons_a[0].teacher} ",
            }
        ),
        *lessons_a[1:],
    ]
    assert diff(lessons_a, tweaked) == []


def test_building_change_alone_emits_moved_with_both_buildings(lessons_a: list[Lesson]) -> None:
    target = lessons_a[0].model_copy(update={"building": "Сокол"})
    moved_lesson = target.model_copy(update={"building": "Варшавская"})
    drafts = diff([target, *lessons_a[1:]], [moved_lesson, *lessons_a[1:]])
    assert len(drafts) == 1
    assert isinstance(drafts[0], MovedDraft)
    assert (drafts[0].from_building, drafts[0].to_building) == ("Сокол", "Варшавская")
    assert drafts[0].from_time == drafts[0].to_time
    assert drafts[0].from_room == drafts[0].to_room


def test_building_and_room_change_share_one_moved_event(lessons_a: list[Lesson]) -> None:
    target = lessons_a[0].model_copy(update={"building": "Сокол", "room": "305"})
    moved_lesson = target.model_copy(update={"building": "Варшавская", "room": "210"})
    drafts = diff([target, *lessons_a[1:]], [moved_lesson, *lessons_a[1:]])
    assert len(drafts) == 1
    assert isinstance(drafts[0], MovedDraft)
    assert (drafts[0].from_building, drafts[0].to_building) == ("Сокол", "Варшавская")
    assert (drafts[0].from_room, drafts[0].to_room) == ("305", "210")


def test_room_change_in_same_building_omits_building_fields(lessons_a: list[Lesson]) -> None:
    target = lessons_a[0].model_copy(update={"building": "Сокол", "room": "305"})
    moved_lesson = target.model_copy(update={"building": "Сокол", "room": "312"})
    (draft,) = diff([target, *lessons_a[1:]], [moved_lesson, *lessons_a[1:]])
    assert isinstance(draft, MovedDraft)
    assert (draft.from_building, draft.to_building) == (None, None)
