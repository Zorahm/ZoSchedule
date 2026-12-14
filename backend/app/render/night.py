"""Ночная тема: переопределения светлого CSS, действуют под `.frame.night`.

Вёрстка и шрифты те же, меняются только цвета. Выходной приглушён,
экзамены и пересдачи остаются заметно красными.
"""

from __future__ import annotations

_RULES = """
h1,.grp,.dow,.ln .t .s,.ln .n,.ln .r,.chip .l,.time .s,.title,.place .num,.empty.off,.logo{color:#eef1f7}
.sub,.hsub,.dat,.ln .t .e,.chip .f,.time .e,.time .pn,.stream,.meta,.place .bld,.upd,.empty{color:#8d96a8}
.ln .b{color:#f59e0b}
.day-bld{color:#f59e0b;background:rgba(245,158,11,.14)}
.week-head{border-bottom-color:#3a4256}
.row + .row{border-top-color:#262d3d}
.k-blue{--dot:#6b9bff}.k-green{--dot:#b2bac9}.k-red{--dot:#ff6a4d}.k-gray{--dot:#b2bac9}
.ln.exam .t .s,.ln.exam .n,.ln.exam .r{color:#ff6a4d}
.row.off .dow,.row.off .dat{color:#677082}
.row.unpub .dow,.none,.none.unpub{color:#677082}
.ln.retake{background:#2c1716}
.ln.retake .t .s,.ln.retake .t .e,.ln.retake .n,.ln.retake .r{color:#ff8066}
.tag.retake,.badge.retake-pill{background:#ff5c40;color:#fff}
.chip.off .l,.chip.off .f{color:#677082}
.chip.na .l,.chip.na .f{color:#555d6e}
.chip.ex .f{color:#ff6a4d}
.chip.on{background:#eef1f7;color:#0e1117}
.chip.on .l{color:#0e1117}
.chip.on .f{color:#555d6e}
.chip.on.ex .f{color:#d93829}
.sheet{background:#161b24;border-color:#262d3d}
.card + .card,.card + .empty{border-top-color:#262d3d}
.card.exam{background:#23181a}
.card.retake{background:#2c1716}
.logo span{color:#ff6a4d}
"""

_FRAME = ".frame.night{background:#0e1117;color:#eef1f7}"


def _scoped(rules: str) -> str:
    """Дописывает `.night ` к каждому селектору: специфичность выше светлых правил."""
    result: list[str] = []
    for rule in rules.split("}"):
        if not rule.strip():
            continue
        selectors, body = rule.split("{", 1)
        scoped = ",".join(f".night {selector.strip()}" for selector in selectors.split(","))
        result.append(f"{scoped}{{{body}}}")
    return "".join(result)


NIGHT_CSS = _FRAME + _scoped(_RULES)
