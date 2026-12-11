"""HTML картинки «Отправить куратору».

Картинка всегда светлая: её пересылают и печатают, ночная тема тут ни к чему. Рисует её
тот же рендерер, что и недельные картинки бота (рамка ``.frame``, ширина 1080).
"""

from __future__ import annotations

import datetime as dt
import html

from app import texts
from app.attendance.models import JournalDay, Mark, Pair, StudentRow
from app.models.domain import weekday_ru
from app.render.fonts import font_css


class ReportError(Exception):
    """Картинку не удалось нарисовать или отправить; текст показывается старосте."""

    def __init__(self, message: str, status: int = 502) -> None:
        super().__init__(message)
        self.message = message
        self.status = status


_CSS = """
*{margin:0;padding:0;box-sizing:border-box}
body{background:#f3f1ed;font-family:Onest,system-ui,sans-serif;color:#141414}
.frame{width:1080px;padding:52px 56px 44px;display:flex;flex-direction:column;gap:24px;background:#f3f1ed}
.head{display:flex;align-items:flex-start;justify-content:space-between;gap:24px}
.head-left{display:flex;flex-direction:column;gap:6px}
.head-right{display:flex;flex-direction:column;align-items:flex-end;text-align:right;gap:6px;padding-top:6px}
h1{font-size:56px;line-height:62px;font-weight:800;letter-spacing:-.025em;color:#141414}
.sub{font-size:22px;line-height:28px;color:#78756e}
.grp{font-size:30px;line-height:36px;font-weight:700;letter-spacing:-.01em;color:#141414}
.hsub{font-size:21px;line-height:28px;color:#78756e;font-variant-numeric:tabular-nums}
.names{display:flex;flex-direction:column;gap:6px}
.nm{display:grid;grid-template-columns:28px 68px minmax(0,1fr);gap:12px;align-items:baseline;
  font-size:20px;line-height:26px;color:#141414}
.nm b{font-weight:700;color:#141414;font-variant-numeric:tabular-nums}
.nm .nt{font-weight:500;color:#78756e;font-variant-numeric:tabular-nums}
table{width:100%;border-collapse:collapse;table-layout:fixed}
th,td{padding:0;text-align:center;font-weight:inherit}
col.n{width:50px}col.who{width:auto}col.pcol{width:106px}
thead th{vertical-align:bottom;padding:8px 6px 12px;border-bottom:2px solid #181818}
thead .t{font-size:22px;line-height:26px;font-weight:700;color:#141414;font-variant-numeric:tabular-nums}
thead .p{margin-top:2px;font-size:15px;line-height:20px;color:#78756e}
thead .num,thead .name{text-align:left;font-size:18px;line-height:24px;font-weight:500;color:#78756e}
thead .num{padding-left:8px}
tbody tr{border-bottom:1px solid #dfddd7}
tbody td,tbody th{height:42px}
tbody .num{font-size:17px;line-height:22px;color:#8a867e;text-align:left;padding-left:8px;
  font-variant-numeric:tabular-nums}
tbody .name{text-align:left;font-size:21px;line-height:26px;font-weight:500;color:#141414;
  white-space:nowrap;overflow:hidden;text-overflow:ellipsis;padding-right:10px}
tbody tr.gone{background:#fae6e5}
tbody tr.gone .num{color:#c9382e}
tbody tr.gone .name{color:#c9382e}
.m{display:inline-grid;place-items:center;width:32px;height:28px;border-radius:7px;
  font-size:18px;line-height:1;font-weight:700;vertical-align:middle}
.m.p{color:#2a8a46}
.m.n{background:#f6d5d2;color:#c9382e}
.m.e{color:#9a968e;font-weight:500}
tfoot td,tfoot th{border-top:2px solid #181818;padding:12px 6px;vertical-align:middle}
tfoot th{text-align:left;padding-left:50px;font-size:20px;line-height:26px;font-weight:700;color:#141414}
tfoot .s{font-size:22px;line-height:26px;font-weight:700;color:#141414;font-variant-numeric:tabular-nums}
tfoot .s.z{color:#8a867e;font-weight:500}
tfoot small{display:block;margin-top:2px;font-size:14px;line-height:18px;font-weight:500;color:#c9382e}
.legend{display:flex;flex-wrap:wrap;align-items:center;gap:10px 20px;margin-top:-8px;
  font-size:18px;line-height:24px;color:#78756e}
.legend>span{display:inline-flex;align-items:center;gap:4px}
.legend .m{width:24px;height:24px;font-size:16px;border-radius:6px}
.legend b{margin-left:auto;font-size:18px;font-weight:500;color:#141414;font-variant-numeric:tabular-nums}
.foot{display:flex;align-items:center;justify-content:space-between;padding-top:18px;
  border-top:1px solid #dfddd7}
.logo{font-size:24px;line-height:30px;font-weight:800;letter-spacing:-.02em;color:#141414}
.logo span{color:#e0442a}
.upd{font-size:18px;line-height:24px;color:#8a867e}
"""

_LETTER: dict[str, tuple[str, str]] = {"present": ("p", "П"), "absent": ("n", "Н")}
_EMPTY = ("e", "–")


def _esc(value: str) -> str:
    return html.escape(value, quote=True)


def _mark(mark: Mark | None) -> str:
    cls, letter = _LETTER.get(mark, _EMPTY) if mark else _EMPTY
    return f'<span class="m {cls}">{letter}</span>'


def _students_word(count: int) -> str:
    return texts.plural(count, ("студент", "студента", "студентов"))


def _pairs_word(count: int) -> str:
    return texts.plural(count, ("пара", "пары", "пар"))


def _head(pairs: list[Pair]) -> str:
    cells = "".join(
        f'<th><div class="t">{_esc(pair.start)}</div><div class="p">{pair.number} пара</div></th>'
        for pair in pairs
    )
    return (
        "<thead><tr>"
        '<th class="num">№</th><th class="name">Студент</th>'
        f"{cells}</tr></thead>"
    )


def _row(index: int, student: StudentRow, pairs: list[Pair]) -> str:
    marks: list[Mark | None] = [student.marks.get(pair.slot) for pair in pairs]
    gone = ' class="gone"' if marks and all(mark == "absent" for mark in marks) else ""
    cells = "".join(f"<td>{_mark(mark)}</td>" for mark in marks)
    return f'<tr{gone}><th class="num">{index}</th><th class="name">{_esc(student.name)}</th>{cells}</tr>'


def _foot(day: JournalDay) -> str:
    cells: list[str] = []
    for pair in day.pairs:
        absent = sum(1 for s in day.students if s.marks.get(pair.slot) == "absent")
        blank = sum(1 for s in day.students if pair.slot not in s.marks)
        number = f'<div class="s{"" if absent else " z"}">{absent or "—"}</div>'
        note = f"<small>не отмечено {blank}</small>" if blank else ""
        cells.append(f"<td>{number}{note}</td>")
    return f'<tfoot><tr><th colspan="2">Отсутствуют</th>{"".join(cells)}</tr></tfoot>'


def _totals(day: JournalDay) -> tuple[int, int]:
    absent = sum(1 for s in day.students for m in s.marks.values() if m == "absent")
    blank = sum(len(day.pairs) - len(s.marks) for s in day.students)
    return absent, blank


def report_html(group: str, day: JournalDay, *, titles: bool, sent_at: dt.datetime) -> str:
    """Таблица дня целиком. ``titles`` — подписать пары названиями (куратору не всегда нужны)."""
    absent, blank = _totals(day)
    names = ""
    if titles:
        rows = "".join(
            f'<div class="nm"><b>{pair.number}</b><span class="nt">{_esc(pair.start)}</span>'
            f"<span>{_esc(pair.title)}</span></div>"
            for pair in day.pairs
        )
        names = f'<div class="names">{rows}</div>'
    cols = '<col class="pcol">' * len(day.pairs)
    table = (
        f'<table><colgroup><col class="n"><col class="who">{cols}</colgroup>'
        f"{_head(day.pairs)}"
        f"<tbody>{''.join(_row(i, s, day.pairs) for i, s in enumerate(day.students, 1))}</tbody>"
        f"{_foot(day)}</table>"
    )
    summary = f"Всего пропусков: {absent}" + (f" · не отмечено: {blank}" if blank else "")
    body = (
        '<div class="head">'
        '<div class="head-left"><h1>Посещаемость</h1>'
        f'<div class="sub">{weekday_ru(day.date)}, {texts.date_long(day.date)} {day.date.year}</div></div>'
        f'<div class="head-right"><div class="grp">{_esc(group)}</div>'
        f'<div class="hsub">{_students_word(len(day.students))}, {_pairs_word(len(day.pairs))}</div></div>'
        "</div>"
        f"{names}{table}"
        '<div class="legend">'
        f'<span>{_mark("present")}— присутствует</span>'
        f'<span>{_mark("absent")}— отсутствует</span>'
        f'<span>{_mark(None)}— не отмечено</span>'
        f"<b>{summary}</b></div>"
        '<div class="foot"><div class="logo">Zo<span>/</span>Schedule</div>'
        f'<div class="upd">Отправлено {texts.date_short(sent_at.date())}, {sent_at:%H:%M}</div></div>'
    )
    return (
        '<!doctype html><html lang="ru"><head><meta charset="utf-8">'
        f"<style>{font_css()}{_CSS}</style></head>"
        f'<body><div class="frame">{body}</div></body></html>'
    )


def file_name(day: dt.date) -> str:
    return f"attendance-{day.isoformat()}.png"
