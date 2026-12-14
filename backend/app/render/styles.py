"""Stylesheet and the in-browser fitting script shared by the day and week pictures.

Split from `templates` so the HTML builders there stay readable: this is the part that
only changes when the design does.
"""

from __future__ import annotations

FRAME_SELECTOR = ".frame"
WIDTH = 1080

TITLE_MAX_LINES = 2
"""A card title longer than this many lines on the day picture is swapped for its short form."""
WEEK_NAME_MIN_PX = 18
"""A week row's name that does not fit shrinks down to this size before it is allowed to wrap."""

# Runs in the browser, once the fonts are in (see the renderer): only real layout can say
# whether a text fits. Day card titles that have a shorter form carry it in `data-short`.
# A week row's name is never cut with "…": it shrinks a little, and only as a last
# resort wraps onto a second line.
FIT_SCRIPT = """
window.fitTitles = function () {
  document.querySelectorAll('.title[data-short]').forEach(function (el) {
    var line = parseFloat(getComputedStyle(el).lineHeight);
    if (el.getBoundingClientRect().height > line * __LINES__ + 1) {
      el.textContent = el.dataset.short;
    }
  });
  document.querySelectorAll('.ln .n').forEach(function (el) {
    var size = parseFloat(getComputedStyle(el).fontSize);
    while (el.scrollWidth > el.clientWidth + 1 && size > __MIN__) {
      size -= 1;
      el.style.fontSize = size + 'px';
    }
    if (el.scrollWidth > el.clientWidth + 1) {
      el.style.whiteSpace = 'normal';
      el.style.textOverflow = 'clip';
    }
  });
};
""".replace("__LINES__", str(TITLE_MAX_LINES)).replace("__MIN__", str(WEEK_NAME_MIN_PX))

CSS = """
*{margin:0;padding:0;box-sizing:border-box}
body{background:#f3f1ed;font-family:Onest,system-ui,sans-serif;color:#141414}
.frame{width:1080px;min-height:var(--h,0);padding:56px 60px 44px;display:flex;flex-direction:column;
  gap:var(--gap);background:#f3f1ed;color:#141414;overflow:hidden}
.head{display:flex;align-items:flex-start;justify-content:space-between;gap:24px}
.head-left{display:flex;flex-direction:column;gap:8px}
.head-right{display:flex;flex-direction:column;align-items:flex-end;text-align:right;gap:8px}
.grp{font-size:32px;line-height:38px;font-weight:700;letter-spacing:-.01em;color:#141414}
.sub{font-size:23px;line-height:28px;color:#78756e}
.hsub{font-size:22px;line-height:28px;color:#78756e;font-variant-numeric:tabular-nums}

/* -- week ----------------------------------------------------------------------------- */
.week-head{align-items:stretch;padding-bottom:22px;border-bottom:2px solid #181818}
.week-head h1{font-size:62px;line-height:66px;font-weight:800;letter-spacing:-.025em}
.week-head .head-right{justify-content:space-between;padding-top:12px}
.week-head .hsub{line-height:28px}
.days{display:flex;flex-direction:column}
.row{display:grid;grid-template-columns:132px minmax(0,1fr);padding:26px 0;align-items:start}
.row + .row{border-top:1px solid #dfddd7}
.who{display:flex;flex-direction:column;gap:4px;padding-right:16px}
.dow{font-size:38px;line-height:42px;font-weight:700;letter-spacing:-.02em;color:#141414}
.dat{font-size:20px;line-height:24px;color:#78756e;white-space:nowrap}
.ls{display:flex;flex-direction:column;gap:12px;min-width:0;padding-top:4px}
.ln{display:grid;grid-template-columns:148px minmax(0,1fr) auto minmax(58px,auto);gap:16px;
  align-items:baseline}
.ln.has-b{grid-template-columns:148px minmax(0,1fr) auto auto minmax(58px,auto)}
.day-bld{display:inline-flex;align-items:center;gap:8px;align-self:flex-start;
  font-size:18px;line-height:24px;font-weight:600;color:#b45309;
  background:rgba(180,83,9,.09);border-radius:8px;padding:3px 10px;margin-bottom:2px}
.day-bld .dot{width:6px;height:6px;border-radius:50%;background:currentColor;flex-shrink:0}
.ln .t{font-size:23px;line-height:30px;font-variant-numeric:tabular-nums;white-space:nowrap}
.ln .t .s{font-weight:500;color:#141414}
.ln .t .e{font-weight:400;color:#78756e}
.ln .n{font-size:24px;line-height:30px;font-weight:500;color:#141414;white-space:nowrap;
  overflow:hidden;text-overflow:ellipsis}
.ln .b{font-size:18px;line-height:30px;font-weight:500;color:#b45309;text-align:right;
  max-width:190px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.ln .k{font-size:21px;line-height:30px;font-weight:500;text-align:right;color:var(--dot)}
.ln .r{font-size:24px;line-height:30px;font-weight:600;text-align:right;color:#141414;
  font-variant-numeric:proportional-nums;white-space:nowrap}
.ln.exam .t .s,.ln.exam .n,.ln.exam .r{color:#d93829}
.k-blue{--dot:#2f6fed}.k-green{--dot:#524f49}.k-red{--dot:#d93829}.k-gray{--dot:#524f49}
.row.off,.row.unpub{padding:18px 0;align-items:baseline}
.row.off .ls,.row.unpub .ls{padding-top:0}
.row.off .dow,.row.unpub .dow{color:#8e8a82}
.none-line{display:grid;grid-template-columns:148px minmax(0,1fr);gap:16px;align-items:baseline}
.none-line .dat{font-size:22px;line-height:30px;color:#8e8a82}
.none{font-size:23px;line-height:30px;color:#8e8a82}
.none.unpub{font-style:italic;color:#9a968e}
.ln.retake{grid-template-columns:148px auto minmax(0,1fr) minmax(58px,auto);gap:14px;
  align-items:center;background:#fce8e6;border-radius:10px;padding:10px 16px;margin:2px -16px 0}
.ln.retake.has-b{grid-template-columns:148px auto minmax(0,1fr) auto minmax(58px,auto)}
.days.with-bld .ln.retake{grid-template-columns:148px auto minmax(0,1fr) auto minmax(58px,auto)}
.ln.retake .t .s,.ln.retake .t .e,.ln.retake .n,.ln.retake .r{color:#d93829}
.tag.retake{background:#d93829;color:#fff;border-radius:999px;padding:3px 12px;
  font-size:18px;line-height:22px;font-weight:600;white-space:nowrap}

/* -- day ------------------------------------------------------------------------------ */
.day-head{align-items:stretch}
.day-head h1{font-size:58px;line-height:64px;font-weight:700;letter-spacing:-.025em}
.day-head .sub{font-size:24px;line-height:30px}
.day-head .head-right{justify-content:space-between;padding-top:12px}
.day-head .hsub{line-height:30px}
.day-head .grp{font-weight:600}
.strip{display:grid;grid-template-columns:repeat(6,minmax(0,1fr));gap:8px;align-items:center}
.chip{display:flex;flex-direction:column;align-items:center;justify-content:center;gap:4px;
  padding:14px 8px;border-radius:14px;text-align:center}
.chip .l{font-size:22px;line-height:26px;font-weight:600;color:#141414;
  font-variant-numeric:tabular-nums;white-space:nowrap}
.chip .f{font-size:17px;line-height:22px;color:#78756e;white-space:nowrap;
  font-variant-numeric:tabular-nums}
.chip.off .l,.chip.off .f,.chip.na .l,.chip.na .f{color:#8e8a82}
.chip.ex .f{color:#d93829;font-weight:600}
.chip.on{background:#1b1b1b;color:#fff}
.chip.on .l{color:#fff}
.chip.on .f{color:#b8b5ae}
.chip.on.ex .f{color:#ff8a7a}
.sheet{background:#fff;border:1px solid #e4e2dc;border-radius:18px;overflow:hidden;
  display:flex;flex-direction:column}
.card{display:grid;grid-template-columns:144px minmax(0,1fr) auto;align-items:start;
  padding:36px 36px}
.card + .card{border-top:1px solid #eceae5}
.card.exam{background:#fdf2f0}
.card.retake{background:#fceceb}
.time{display:flex;flex-direction:column;justify-content:center}
.time .s{font-size:40px;line-height:44px;font-weight:600;color:#141414;
  font-variant-numeric:tabular-nums}
.time .e{font-size:26px;line-height:32px;color:#78756e;font-variant-numeric:tabular-nums;
  margin-top:2px}
.time .pn{margin-top:14px;font-size:21px;line-height:26px;color:#8a867e}
.body{display:flex;flex-direction:column;gap:8px;padding:0 28px;min-width:0}
.tags{display:flex;align-items:baseline;flex-wrap:wrap;gap:7px;font-size:23px;line-height:28px}
.badge{font-weight:600;color:var(--dot)}
.badge.retake-pill{background:#d93829;color:#fff;border-radius:999px;padding:3px 14px;
  font-size:20px;line-height:24px;font-weight:600}
.stream{color:#78756e;font-weight:400}
.title{font-size:34px;line-height:42px;font-weight:600;color:#141414;text-wrap:balance;
  overflow-wrap:break-word}
.meta{font-size:25px;line-height:31px;color:#78756e;margin-top:2px}
.meta.unknown{font-style:italic}
.place{display:flex;flex-direction:column;align-items:center;justify-content:center;
  align-self:center;justify-self:end;gap:4px;text-align:center;min-width:204px}
.place .num{font-size:42px;line-height:46px;font-weight:600;color:#141414;
  font-variant-numeric:proportional-nums;overflow-wrap:anywhere}
.place .bld{font-size:22px;line-height:28px;color:#78756e;white-space:nowrap}
.empty{display:flex;align-items:center;justify-content:center;padding:96px 48px;
  font-size:32px;color:#78756e}
.empty.off{font-size:56px;line-height:64px;font-weight:700;color:#141414}
.card + .empty{border-top:1px solid #eceae5}

/* -- footer --------------------------------------------------------------------------- */
.foot{display:flex;align-items:center;justify-content:space-between;padding-top:10px}
.week-frame .foot{padding-top:20px}
.logo{font-size:30px;line-height:34px;font-weight:800;letter-spacing:-.02em;color:#141414}
.logo span{color:#e0442a}
.upd{font-size:21px;line-height:26px;color:#8a867e;font-variant-numeric:tabular-nums}
"""
