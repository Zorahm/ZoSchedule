/* Журнал старосты: загрузка дня, отметки с автосохранением, смена дня сама. */
(function () {
  'use strict';
  var Zo = (window.Zo = window.Zo || {});
  var h = Zo.h, tg = window.Telegram && window.Telegram.WebApp;

  var POLL_MS = 45000, FLUSH_MS = 350, RETRY_MS = 4000;
  var S = { active: false, data: null, view: null, weekOf: null, save: 'saved', mode: 'absent', pair: null, autoPair: true, queue: new Map(), flushTimer: null, sheet: null };
  var top, main, foot;

  function students() { return S.data.day.students; }
  function byId(id) { return students().find(function (s) { return s.id === id; }); }
  function pairAt(slot) { return S.data.day.pairs.find(function (p) { return p.slot === slot; }); }
  function editable() { return S.data && S.data.day.state === 'open' && students().length > 0; }

  /* ---------- отрисовка ---------- */

  function nowSlot() {
    var day = S.data.day;
    if (day.date !== Zo.today()) return null;
    var p = Zo.chrome.progress(day).now;
    return p ? p.slot : null;
  }

  function drawChrome() {
    var data = S.data, on = {
      roster: openRoster, send: openSend, back: function () { go(null); }, pick: go,
      week: function (step) { S.weekOf = Zo.addDays(data.week[0].date, step); load(); },
    };
    top.replaceChildren(Zo.chrome.header(data, S.save, on));
    foot.replaceChildren();
    if (!editable()) return;
    var day = data.day, pairIdx = S.pair ? day.pairs.findIndex(function (p) { return p.slot === S.pair; }) : -1;
    var pair = pairIdx >= 0 ? day.pairs[pairIdx] : null, all = Zo.table.stats(day), stats = all;
    if (pair) stats = { total: day.students.length, marked: all.slots[pair.slot].marked, absent: all.slots[pair.slot].absent };
    var canCopyPrev = pairIdx > 0 && all.slots[pair.slot].marked < day.students.length && all.slots[day.pairs[pairIdx - 1].slot].marked > 0;
    foot.append(Zo.chrome.bar(stats, S.mode, { scoped: !!pair, fill: fillRest, send: openSend,
      copyPrev: canCopyPrev ? function () { copyFromPrev(pairIdx); } : null,
      mode: function (m) { S.mode = m; Zo.haptic('select'); drawChrome(); } }));
  }

  function defaultPair(day) {
    if (!day.pairs.length) return null;
    var live = day.date === Zo.today() ? nowSlot() : null;
    if (live) return live;
    var all = Zo.table.stats(day), total = day.students.length;
    var open = day.pairs.find(function (p) { return all.slots[p.slot].marked < total; });
    return (open || day.pairs[0]).slot;
  }

  function pairFilterBar(day) {
    if (!day.pairs.length) return null;
    var all = Zo.table.stats(day), total = day.students.length;
    return h('div', { class: 'pair-bar', role: 'tablist', 'aria-label': 'Фильтр пар' },
      h('button', { class: 'pair-pill' + (!S.pair ? ' on' : ''), role: 'tab', 'aria-selected': !S.pair ? 'true' : 'false',
        onclick: function () { setPair(null); } }, 'Все'),
      day.pairs.map(function (p) {
        var on = S.pair === p.slot, done = total > 0 && all.slots[p.slot].marked === total;
        return h('button', { class: 'pair-pill' + (on ? ' on' : ''), role: 'tab', 'aria-selected': on ? 'true' : 'false',
          onclick: function () { setPair(p.slot); } }, p.start, done ? h('span', { class: 'pair-ok', 'aria-label': 'отмечена' }, '✓') : null);
      }));
  }

  function pairInfoLine(day) {
    var pair = S.pair && pairAt(S.pair);
    if (!pair) return null;
    var teacher = pair.teacher ? pair.teacher.replace(/([А-ЯЁ]\.)\s+([А-ЯЁ]\.)/g, '$1\u00a0$2') : null;
    var text = [pair.title, pair.room ? 'ауд.\u00a0' + pair.room : null, teacher].filter(Boolean).join(', ');
    return h('button', { class: 'pair-info', onclick: function () { openPair(pair.slot); }, 'aria-label': 'Подробнее о паре' }, text);
  }

  function syncFilterUI() {
    var day = S.data.day, all = Zo.table.stats(day), total = day.students.length;
    main.querySelectorAll('.pair-pill').forEach(function (el, idx) {
      if (idx === 0) {
        el.classList.toggle('on', !S.pair);
        el.setAttribute('aria-selected', !S.pair ? 'true' : 'false');
        return;
      }
      var p = day.pairs[idx - 1];
      if (!p) return;
      var on = S.pair === p.slot, done = total > 0 && all.slots[p.slot].marked === total;
      el.classList.toggle('on', on);
      el.setAttribute('aria-selected', on ? 'true' : 'false');
      var ok = el.querySelector('.pair-ok');
      if (done && !ok) el.append(h('span', { class: 'pair-ok', 'aria-label': 'отмечена' }, '✓'));
      else if (!done && ok) ok.remove();
    });
    var oldInfo = main.querySelector('.pair-info'), nextInfo = pairInfoLine(day), sheet = main.querySelector('.sheet');
    if (oldInfo && nextInfo) oldInfo.replaceWith(nextInfo);
    else if (oldInfo) oldInfo.remove();
    else if (nextInfo && sheet) sheet.before(nextInfo);
  }

  function syncHeadSticky() {
    var pane = document.getElementById('pane-journal'), sheet = main.querySelector('.sheet');
    if (!pane || !sheet) return;
    var thead = sheet.querySelector('thead');
    if (!thead) return;
    var topOffset = sheet.getBoundingClientRect().top - pane.getBoundingClientRect().top;
    var maxShift = Math.max(0, sheet.offsetHeight - thead.offsetHeight - 46);
    var shift = Math.max(0, Math.min(maxShift, -topOffset));
    thead.style.transform = shift > 0 ? 'translate3d(0,' + shift + 'px,0)' : '';
    thead.classList.toggle('stuck', shift > 0);
  }

  function drawBody() {
    var day = S.data.day;
    if (!editable()) {
      main.replaceChildren(Zo.chrome.placeholder(S.data, { roster: openRoster }));
      return;
    }
    var sheet = Zo.table.build(day, nowSlot());
    Zo.table.bind(sheet, {
      tap: tapCell,
      rowTap: function (sid) { if (S.pair) tapRow(sid, S.pair); },
      rowClear: function (sid) { if (S.pair) { applyOne(sid, S.pair, null); Zo.haptic('warning'); } },
      clear: function (sid, slot) { applyOne(sid, slot, null); Zo.haptic('warning'); },
      pair: setPair,
      student: openStudent,
    });
    Zo.table.select(sheet, S.pair);
    var nodes = [pairFilterBar(day), pairInfoLine(day), sheet].filter(Boolean);
    main.replaceChildren.apply(main, nodes);
    syncHeadSticky();
  }

  function render() { drawChrome(); drawBody(); syncBackButton(); }

  /** После правки меняются только цифры: таблицу и её прокрутку не трогаем. */
  function recount() {
    var sheet = main.querySelector('.sheet');
    var all = sheet ? Zo.table.refresh(sheet, S.data.day) : Zo.table.stats(S.data.day);
    var entry = S.data.week.find(function (e) { return e.date === S.data.day.date; });
    if (entry) { entry.marked = all.marked; entry.total = all.total; }
    syncFilterUI();
    drawChrome();
  }

  /* ---------- загрузка ---------- */

  async function load(quiet) {
    try {
      var data = await Zo.api.journal(S.view, S.weekOf);
      var changed = S.data && !S.view && data.current_day !== S.data.current_day;
      Zo.syncClock(data.now);
      var pane = document.getElementById('pane-journal'), scroll = main.querySelector('.sheet');
      var pos = pane && !changed && data.day.date === (S.data && S.data.day.date) ? [pane.scrollTop, scroll ? scroll.scrollLeft : 0] : null;
      S.data = data;
      mergeQueued();
      if (S.autoPair && data.day.state === 'open') S.pair = defaultPair(data.day);
      else if (S.pair && !pairAt(S.pair)) S.pair = null;
      S.weekOf = data.week[0].date;
      render();
      if (pos) {
        pane.scrollTop = pos[0];
        var next = main.querySelector('.sheet');
        if (next) next.scrollLeft = pos[1];
        syncHeadSticky();
      }
      if (changed) Zo.sheets.toast('Открылся новый день: ' + Zo.weekday(data.current_day));
      if (S.save === 'offline' && !S.queue.size) setSave('saved');
    } catch (e) {
      if (quiet && S.data) return;
      main.replaceChildren(Zo.chrome.failure(e, function () { load(); }));
      top.replaceChildren();
      foot.replaceChildren();
    }
  }

  /** Ответ сервера не должен стирать то, что ещё не отправлено. */
  function mergeQueued() {
    S.queue.forEach(function (entry) {
      if (entry.date !== S.data.day.date) return;
      var student = byId(entry.sid);
      if (student) { if (entry.mark) student.marks[entry.slot] = entry.mark; else delete student.marks[entry.slot]; }
    });
  }

  function go(day) { S.pair = null; S.autoPair = true; S.view = day; if (day) S.weekOf = null; load(); }

  /* ---------- отметки ---------- */

  function setSave(state) { S.save = state; var el = top.querySelector('.save'); if (el) drawChrome(); }

  function put(student, slot, mark) {
    if (mark) student.marks[slot] = mark; else delete student.marks[slot];
    var pair = pairAt(slot), sheet = main.querySelector('.sheet');
    if (sheet && pair) Zo.table.paint(sheet, student, pair, mark);
    S.queue.set(S.data.day.date + '|' + student.id + '|' + slot, { date: S.data.day.date, sid: student.id, slot: slot, mark: mark });
  }

  function applyOne(sid, slot, mark) {
    var student = byId(sid);
    if (!student) return;
    put(student, slot, mark);
    afterEdit();
  }

  function afterEdit() { recount(); scheduleFlush(FLUSH_MS); }

  function tapCell(sid, slot) {
    var student = byId(sid), current = student.marks[slot];
    Zo.haptic('select');
    applyOne(sid, slot, current === 'present' ? 'absent' : 'present');
  }

  function tapRow(sid, slot) {
    var student = byId(sid), current = student.marks[slot] || null;
    Zo.haptic('select');
    applyOne(sid, slot, current === S.mode ? null : S.mode);
  }

  /** Массовая правка с возможностью откатить: меняет ячейки и запоминает, что было. */
  function bulk(cells, mark, text) {
    var before = [];
    cells.forEach(function (c) {
      var was = c.student.marks[c.slot] || null;
      if (was !== mark) { before.push({ student: c.student, slot: c.slot, mark: was }); put(c.student, c.slot, mark); }
    });
    if (!before.length) { Zo.sheets.toast('Менять нечего'); return; }
    afterEdit();
    Zo.haptic('success');
    Zo.sheets.toast(text(before.length), function () {
      before.forEach(function (b) { put(b.student, b.slot, b.mark); });
      afterEdit();
    });
  }

  function setPair(slot) {
    S.autoPair = false;
    S.pair = slot || null;
    Zo.haptic('select');
    var sheet = main.querySelector('.sheet');
    if (sheet) Zo.table.select(sheet, S.pair);
    syncFilterUI();
    drawChrome();
    syncHeadSticky();
  }

  function copyFromPrev(pairIdx) {
    var pairs = S.data.day.pairs, prev = pairs[pairIdx - 1], curr = pairs[pairIdx];
    if (!prev || !curr) return;
    var before = [];
    students().forEach(function (s) {
      if (!s.marks[curr.slot] && s.marks[prev.slot]) {
        before.push({ student: s, slot: curr.slot, mark: null });
        put(s, curr.slot, s.marks[prev.slot]);
      }
    });
    if (!before.length) { Zo.sheets.toast('Копировать нечего'); return; }
    afterEdit();
    Zo.haptic('success');
    Zo.sheets.toast('Скопировал с ' + prev.number + ' пары (' + before.length + ')', function () {
      before.forEach(function (b) { put(b.student, b.slot, b.mark); });
      afterEdit();
    });
  }

  function fillRest() {
    var restMode = S.mode === 'absent' ? 'present' : 'absent';
    var cells = [], pairs = S.data.day.pairs.filter(function (p) { return !S.pair || p.slot === S.pair; });
    students().forEach(function (s) {
      pairs.forEach(function (p) { if (!s.marks[p.slot]) cells.push({ student: s, slot: p.slot }); });
    });
    var letter = restMode === 'absent' ? 'Н' : 'П', where = S.pair ? ', ' + pairAt(S.pair).number + ' пара' : '';
    bulk(cells, restMode, function (n) { return 'Поставил ' + letter + ' в ' + n + ' ' + Zo.plural(n, 'ячейку', 'ячейки', 'ячеек') + where; });
  }

  function openPair(slot) {
    var pair = pairAt(slot), all = Zo.table.stats(S.data.day);
    Zo.sheets.pair(pair, all.slots[slot], students().length, function (mark) {
      var cells = students().map(function (s) { return { student: s, slot: slot }; });
      bulk(cells, mark, function (n) { return (mark === 'present' ? 'П' : mark === 'absent' ? 'Н' : 'Сброс') + ' в ' + n + ' ' + Zo.plural(n, 'ячейке', 'ячейках', 'ячейках') + ', ' + pair.number + ' пара'; });
    });
  }

  function openStudent(sid) {
    var student = byId(sid), pairs = S.data.day.pairs;
    var marked = pairs.filter(function (p) { return student.marks[p.slot]; }).length;
    var absent = pairs.filter(function (p) { return student.marks[p.slot] === 'absent'; }).length;
    Zo.sheets.student(student, pairs.length, marked, absent, function (mark) {
      var cells = pairs.map(function (p) { return { student: student, slot: p.slot }; });
      bulk(cells, mark, function () { return Zo.shortName(student.name) + (mark === 'absent' ? ': Н весь день' : mark ? ': П весь день' : ': сброшено'); });
    });
  }

  /* ---------- отправка ---------- */

  function scheduleFlush(ms) { clearTimeout(S.flushTimer); S.flushTimer = setTimeout(flush, ms); setSave('saving'); }

  async function flush() {
    if (!S.queue.size) { setSave('saved'); return; }
    var sent = Array.from(S.queue.entries()), byDate = {};
    sent.forEach(function (pair) { (byDate[pair[1].date] = byDate[pair[1].date] || []).push(pair[1]); });
    try {
      for (var date in byDate) {
        await Zo.api.marks(date, byDate[date].map(function (c) { return { student_id: c.sid, slot: c.slot, mark: c.mark }; }));
      }
      sent.forEach(function (pair) { if (S.queue.get(pair[0]) === pair[1]) S.queue.delete(pair[0]); });
      if (S.queue.size) scheduleFlush(FLUSH_MS); else setSave('saved');
    } catch (e) {
      if (e.status === 403 || e.status === 404) {
        S.queue.clear(); setSave('saved');
        Zo.sheets.toast(e.message); load(true);
      } else { setSave('offline'); clearTimeout(S.flushTimer); S.flushTimer = setTimeout(flush, RETRY_MS); }
    }
  }

  /* ---------- картинка для куратора ---------- */

  function openSend() {
    var day = S.data.day, all = Zo.table.stats(day);
    Zo.sheets.send({
      title: Zo.weekday(day.date) + ', ' + Zo.dayLabel(day.date),
      students: students().length, pairs: day.pairs.length, left: all.total - all.marked,
    }, async function (options) {
      // Картинку рисует бот по базе, поэтому всё набранное должно успеть до неё долететь.
      clearTimeout(S.flushTimer);
      await flush();
      if (S.queue.size) throw new Error('Нет связи: последние отметки ещё не сохранены');
      await Zo.api.sendReport(day.date, options);
    });
  }

  /* ---------- список группы ---------- */

  async function openRoster() {
    try {
      var roster = await Zo.api.roster();
      Zo.roster.open(roster.students, async function (list) {
        await Zo.api.saveRoster(list);
        await load(true);
      }, syncBackButton);
      syncBackButton();
    } catch (e) { Zo.sheets.toast(e.message); }
  }

  /* ---------- Telegram ---------- */

  function setTheme() {
    if (!tg) return;
    document.documentElement.dataset.theme = tg.colorScheme === 'dark' ? 'dark' : 'light';
    var bg = getComputedStyle(document.documentElement).getPropertyValue('--bg').trim();
    try { tg.setHeaderColor(bg); tg.setBackgroundColor(bg); if (tg.setBottomBarColor) tg.setBottomBarColor(bg); } catch (e) { /* старый клиент */ }
  }

  function syncBackButton() {
    if (!tg || !tg.BackButton) return;
    var overlay = Zo.roster.isOpen() || Zo.sheets.isOpen();
    if (overlay) tg.BackButton.show(); else tg.BackButton.hide();
  }

  function boot() {
    var app = document.getElementById('pane-journal');
    top = h('div', { class: 'slot-top' }); main = h('main', { style: 'flex:none;display:flex;flex-direction:column' }); foot = h('div', { class: 'journal-foot' });
    app.append(top, main, foot);
    app.addEventListener('scroll', syncHeadSticky, { passive: true });
    if (tg) {
      tg.ready(); tg.expand();
      try { tg.disableVerticalSwipes(); } catch (e) { /* не везде есть */ }
      tg.onEvent('themeChanged', setTheme);
      tg.BackButton.onClick(function () { if (Zo.roster.isOpen()) document.querySelector('.screen .icon-btn').click(); else Zo.sheets.close(); });
    }
    setTheme();
    Zo.sheets.onClose = syncBackButton;
    setInterval(function () { if (S.active && !S.queue.size && !document.hidden && !Zo.roster.isOpen()) load(true); }, POLL_MS);
    setInterval(function () { if (S.active && S.data && !document.hidden) { drawChrome(); } }, 30000);
    document.addEventListener('visibilitychange', function () { if (S.active && !document.hidden) load(true); });
  }

  /** Журнал живёт только на своей вкладке: загружается при первом заходе и опрашивается, пока открыт. */
  function setActive(on) {
    S.active = on;
    if (!on) return;
    if (S.data) load(true); else load();
  }

  Zo.app = { boot: boot, state: S, setActive: setActive };
  boot();
})();
