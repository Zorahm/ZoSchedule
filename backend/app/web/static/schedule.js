/* Расписание: день крупно, неделя полосой, весь год вперёд через календарь.
   Данные подгружаются по месяцам и копятся в S.days; рисуем всегда из кэша. */
(function () {
  'use strict';
  var Zo = (window.Zo = window.Zo || {});
  var h = Zo.h;

  var POLL_MS = 120000, SWIPE_PX = 56, GAP_MIN = 30;
  var S = { days: {}, loaded: {}, sel: null, today: null, group: '', headman: false, publishedTo: null, min: null, max: null };
  var root, top, list, started = false, swipe = null;

  /* ---------- границы и месяцы ---------- */

  function monthKey(iso) { return iso.slice(0, 7); }
  function monthStart(key) { return key + '-01'; }
  function monthEnd(key) { var p = key.split('-'); return Zo.dayIso(new Date(+p[0], +p[1], 0)); }
  function shiftMonth(key, n) { var p = key.split('-'), d = new Date(+p[0], +p[1] - 1 + n, 1); return Zo.dayIso(d).slice(0, 7); }

  /** Назад два месяца, вперёд двенадцать: «весь год» от сегодня. */
  function setBounds() {
    S.min = monthStart(shiftMonth(monthKey(S.today), -2));
    S.max = monthEnd(shiftMonth(monthKey(S.today), 12));
  }

  async function ensure(key) {
    if (S.loaded[key]) return;
    var data = await Zo.api.schedule(monthStart(key), monthEnd(key));
    Zo.syncClock(data.now);
    S.group = data.group; S.headman = data.headman; S.publishedTo = data.published_to;
    data.days.forEach(function (day) { S.days[day.date] = day; });
    S.loaded[key] = true;
  }

  function ensureWeek(iso) {
    var monday = Zo.monday(iso), keys = {};
    keys[monthKey(monday)] = 1; keys[monthKey(Zo.addDays(monday, 6))] = 1;
    return Promise.all(Object.keys(keys).map(ensure));
  }

  /* ---------- пометки и тексты ---------- */

  function count(n) { return n + ' ' + Zo.plural(n, 'пара', 'пары', 'пар'); }
  function clock(min) { var hrs = Math.floor(min / 60), m = min % 60; return (hrs ? hrs + ' ч ' : '') + (m ? m + ' мин' : '').trim(); }

  /* ---------- карточки ---------- */

  /** Цвет типа пары: по подписи с сервера (texts.kind_label). Незнакомый тип остаётся нейтральным. */
  var KINDS = { 'лекция': 'lecture', 'практика': 'practice', 'лр': 'lab', 'семинар': 'seminar', 'зачёт': 'exam', 'экзамен': 'exam' };
  function kindClass(kind) { return 'k-' + (KINDS[kind.trim().toLowerCase()] || 'other'); }

  function lessonCard(lesson, live) {
    var place = [lesson.room, lesson.building ? 'корп. ' + lesson.building : null].filter(Boolean).join(', ');
    return h('li', { class: 'les' + (live ? ' now' : '') + (lesson.exam ? ' exam' : '') },
      h('div', { class: 'les-top' },
        h('time', { class: 'mono' }, lesson.start + '–' + lesson.end),
        place ? h('span', { class: 'room' }, place) : null),
      h('div', { class: 'les-title' }, lesson.title),
      h('div', { class: 'les-meta' },
        lesson.teacher ? h('span', { class: 'who' }, lesson.teacher) : h('span', { class: 'who unknown' }, 'преподаватель не указан на сайте'),
        h('span', { class: 'kind ' + kindClass(lesson.kind) }, lesson.kind)),
      lesson.stream.length ? h('div', { class: 'les-stream' }, 'вместе с гр. ' + lesson.stream.join(', ')) : null,
      live ? h('div', { class: 'tags' }, h('span', { class: 'tag live' }, 'Идёт сейчас')) : null);
  }

  function gapRow(minutes) { return h('li', { class: 'gap mono', 'aria-label': 'Окно ' + clock(minutes) }, 'окно ' + clock(minutes)); }

  function lessonItems(day) {
    var live = null;
    if (day.date === Zo.today()) {
      var now = Zo.nowMinutes();
      day.lessons.forEach(function (l) { if (Zo.minutes(l.start) <= now && now < Zo.minutes(l.end)) live = l; });
    }
    var out = [], prev = null;
    day.lessons.forEach(function (lesson) {
      if (prev) {
        var gap = Zo.minutes(lesson.start) - Zo.minutes(prev.end);
        if (gap >= GAP_MIN) out.push(gapRow(gap));
      }
      prev = lesson;
      out.push(lessonCard(lesson, lesson === live));
    });
    return out;
  }

  function nextLessonDay(fromIso) {
    var keys = Object.keys(S.days).filter(function (iso) {
      return iso > fromIso && S.days[iso] && S.days[iso].state === 'lessons' && S.days[iso].lessons.length > 0;
    }).sort();
    return keys.length ? S.days[keys[0]] : null;
  }

  function emptyState(day) {
    if (day.state === 'lessons') return null;
    if (day.state === 'unpublished') {
      return h('div', { class: 'void dashed' }, h('div', { class: 'void-t' }, 'Ещё не опубликовано'),
        h('p', null, 'Сайт колледжа ещё не выложил расписание на эту дату. Это не выходной.'));
    }
    if (day.state === 'nodata') return h('div', { class: 'void' }, h('div', { class: 'void-t' }, 'Нет данных'), h('p', null, 'Расписание за этот день бот не застал.'));
    var nextDay = nextLessonDay(day.date);
    var hint = null;
    if (nextDay) {
      var prep = Zo.parseDay(nextDay.date).getDay() === 2 ? 'во ' : 'в ';
      hint = h('p', { class: 'void-next' }, 'Ближайшие пары ' + prep + Zo.weekdayIn(nextDay.date) + ' с ' + nextDay.lessons[0].start);
    }
    return h('div', { class: 'void' }, h('div', { class: 'void-t' }, 'Выходной'), h('p', null, 'В этот день пар нет'), hint);
  }

  /* ---------- шапка и полоса недели ---------- */

  function stripDay(iso) {
    var day = S.days[iso], mark = day && day.state === 'lessons' ? 'has' : '';
    var unusable = !day || day.state === 'unpublished' || day.state === 'nodata';
    return h('button', { class: 'wd ' + mark + (iso === S.sel ? ' sel' : '') + (iso === Zo.today() ? ' today' : '') + (unusable ? ' dim' : ''),
      'aria-pressed': iso === S.sel ? 'true' : 'false', 'aria-label': Zo.weekday(iso) + ', ' + Zo.dayLabel(iso), onclick: function () { select(iso); } },
      h('span', { class: 'w' }, Zo.weekdayShort(iso)), h('span', { class: 'n mono' }, Zo.parseDay(iso).getDate()), h('i'));
  }

  /* ---------- ярлык на рабочем столе ---------- */

  var tg = window.Telegram && window.Telegram.WebApp;

  /** Кнопка есть, только если Telegram умеет ярлыки и приложения ещё нет на экране телефона. */
  function homeButton() {
    if (!tg || !tg.addToHomeScreen || (S.home !== 'unknown' && S.home !== 'missed')) return null;
    return h('button', { class: 'icon-btn', 'aria-label': 'Добавить на экран телефона', title: 'Добавить на экран телефона',
      onclick: function () { Zo.haptic('select'); try { tg.addToHomeScreen(); } catch (e) { Zo.sheets.toast('Не получилось добавить ярлык'); } } }, Zo.line('pin'));
  }

  function watchHome() {
    if (!tg || !tg.checkHomeScreenStatus) return;
    try {
      tg.checkHomeScreenStatus(function (status) { S.home = status; if (S.sel) drawTop(); });
      tg.onEvent('homeScreenAdded', function () { S.home = 'added'; if (S.sel) drawTop(); });
    } catch (e) { /* старый клиент: кнопки не будет */ }
  }

  function drawTop() {
    var day = S.days[S.sel], monday = Zo.monday(S.sel), days = [];
    for (var i = 0; i < 6; i++) days.push(stripDay(Zo.addDays(monday, i)));
    var sub = Zo.dayLabel(S.sel) + (day && day.state === 'lessons' ? ', ' + count(day.lessons.length) : '');
    Zo.fill(top, h('div', { class: 'top' },
      h('div', { class: 'head-main' },
        h('div', { class: 'head-row' },
          h('h1', null, Zo.weekday(S.sel)),
          h('div', { class: 'head-actions' },
            h('span', { class: 'grp' }, S.group),
            homeButton(),
            h('button', { class: 'icon-btn', 'aria-label': 'Календарь на год', onclick: openCalendar }, Zo.line('calendar')))),
        h('div', { class: 'sub-row' },
          h('div', { class: 'sub' }, sub),
          S.sel !== Zo.today() ? h('button', { class: 'pill', onclick: function () { select(Zo.today()); } }, 'Сегодня') : null)),
      h('div', { class: 'wk' },
        h('button', { class: 'step', 'aria-label': 'Прошлая неделя', onclick: function () { select(Zo.monday(Zo.addDays(S.sel, -7))); } }, Zo.line('prev')),
        h('div', { class: 'wk-days' }, days),
        h('button', { class: 'step', 'aria-label': 'Следующая неделя', onclick: function () { select(Zo.monday(Zo.addDays(S.sel, 7))); } }, Zo.line('next')))));
  }

  function drawList() {
    var day = S.days[S.sel], items = lessonItems(day), empty = emptyState(day);
    Zo.fill(list, [h('ul', { class: 'lessons' }, items), empty]);
  }

  function render() { drawTop(); drawList(); }

  /* ---------- действия ---------- */

  /** Воскресенья в расписании нет: это всегда выходной, выбрать его нельзя. */
  function skipSunday(iso) {
    if (Zo.parseDay(iso).getDay() !== 0) return iso;
    return Zo.addDays(iso, S.sel && iso < S.sel ? -1 : 1);
  }

  async function select(iso, quiet) {
    iso = skipSunday(iso);
    if (iso < S.min) iso = S.min;
    if (iso > S.max) iso = S.max;
    try { await ensureWeek(iso); } catch (e) { if (!quiet) Zo.sheets.toast(e.message); return; }
    if (!quiet && iso !== S.sel) Zo.haptic('select');
    S.sel = iso;
    render();
    if (!quiet) list.scrollTop = 0;
  }

  function openCalendar() {
    Zo.calendar.open({ state: S, ensure: ensure, pick: function (iso) { Zo.sheets.close(); select(iso); } });
  }

  function onTouch(event) {
    var t = event.changedTouches[0];
    if (event.type === 'touchstart') { swipe = { x: t.clientX, y: t.clientY }; return; }
    if (!swipe) return;
    var dx = t.clientX - swipe.x, dy = t.clientY - swipe.y;
    swipe = null;
    if (Math.abs(dx) > SWIPE_PX && Math.abs(dy) < Math.abs(dx) / 2) select(Zo.addDays(S.sel, dx < 0 ? 1 : -1));
  }

  function failure(error, retry) {
    var outside = error.status === 401;
    list.replaceChildren(h('div', { class: 'void' }, h('div', { class: 'void-t' }, outside ? 'Откройте из Telegram' : 'Не получилось загрузить'),
      h('p', null, error.message), outside ? null : h('button', { class: 'btn', onclick: retry }, 'Повторить')));
  }

  /* ---------- запуск ---------- */

  async function start() {
    try {
      S.loaded = {}; S.days = {};
      var first = await Zo.api.schedule();
      Zo.syncClock(first.now);
      S.today = Zo.today(); S.group = first.group; S.headman = first.headman;
      setBounds();
      await select(S.sel && S.sel >= S.min ? S.sel : S.today, true);
      started = true;
      if (Zo.shell) Zo.shell.headman(S.headman);
    } catch (e) {
      top.replaceChildren();
      failure(e, start);
    }
  }

  /** Тихое обновление: новые снимки приходят сами, экран не прыгает. */
  async function refresh() {
    if (!started || document.hidden) return;
    var keys = Object.keys(S.loaded);
    S.loaded = {};
    try { await Promise.all(keys.map(ensure)); if (S.sel) { var was = list.scrollTop; render(); list.scrollTop = was; } }
    catch (e) { keys.forEach(function (k) { S.loaded[k] = true; }); /* оставляем показанное */ }
  }

  function boot(el) {
    root = el;
    top = h('div', { class: 'slot-top' });
    list = h('main', { class: 'sch-list' });
    list.addEventListener('touchstart', onTouch, { passive: true });
    list.addEventListener('touchend', onTouch, { passive: true });
    root.append(top, list);
    watchHome();
    setInterval(refresh, POLL_MS);
    document.addEventListener('visibilitychange', function () { if (!document.hidden) refresh(); });
    start();
  }

  Zo.schedule = { boot: boot, state: S, monthKey: monthKey, monthStart: monthStart, monthEnd: monthEnd, shiftMonth: shiftMonth };
})();
