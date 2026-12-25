/* Оболочка: вкладки («Расписание» для всех, «Журнал» для старосты, «Оповещение» для владельца)
   и навигация внизу. Скрытые разделы не инициализируются, пока на них не перешли. */
(function () {
  'use strict';
  var Zo = (window.Zo = window.Zo || {});
  var h = Zo.h;

  var ALL_TABS = [
    ['schedule', 'Расписание', 'schedule'],
    ['journal', 'Журнал', 'journal'],
    ['announce', 'Оповещение', 'announce'],
  ];
  // Короткий список не сжимает пилюлю: иначе она дёргается от каждого касания.
  var STEP_PX = 12, MIN_TOP = 48, MIN_RANGE = 160;
  var current = 'schedule', nav = null, lens = null, panes = {}, lastTop = new WeakMap();
  var visible = ['schedule'];

  function setCompact(on) {
    if (nav && nav.classList.contains('compact') !== on) nav.classList.toggle('compact', on);
  }

  function show(name) {
    if (visible.indexOf(name) < 0) name = 'schedule';
    if (nav && name === current && nav.dataset.ready) return;
    current = name;
    Object.keys(panes).forEach(function (key) { panes[key].hidden = key !== name; });
    if (nav) {
      nav.querySelectorAll('.tab').forEach(function (tab, i) {
        var on = tab.dataset.tab === name;
        tab.classList.toggle('on', on);
        if (on) { tab.setAttribute('aria-current', 'page'); nav.style.setProperty('--i', i); }
        else tab.removeAttribute('aria-current');
      });
      setCompact(false);
      if (nav.dataset.ready) {
        // Перезапуск анимации «капли»: без чтения раскладки браузер склеит снятие и установку класса.
        lens.classList.remove('jelly');
        void lens.offsetWidth;
        lens.classList.add('jelly');
        Zo.haptic('select');
      }
      nav.dataset.ready = '1';
    }
    Zo.app.setActive(name === 'journal');
    if (Zo.announce) Zo.announce.setActive(name === 'announce');
  }

  /** Сжимаем пилюлю только от прокрутки расписания: журнал её не прокручивает под собой. */
  function onScroll(event) {
    var el = event.target;
    if (!el || !el.closest || !el.closest('#pane-schedule')) return;
    var range = el.scrollHeight - el.clientHeight;
    if (range < MIN_RANGE) { setCompact(false); return; }
    // Отскок iOS за края уводит scrollTop за границы; без зажима отскок внизу читался как «вверх».
    var now = Math.max(0, Math.min(el.scrollTop, range)), was = lastTop.get(el) || 0;
    if (Math.abs(now - was) < STEP_PX) return;
    lastTop.set(el, now);
    setCompact(now > was && now > MIN_TOP);
  }

  function tabsFor(showJournal, showAnnounce) {
    return ALL_TABS.filter(function (t) {
      if (t[0] === 'journal') return !!showJournal;
      if (t[0] === 'announce') return !!showAnnounce;
      return true;
    });
  }

  function build(tabs) {
    if (nav) nav.remove();
    lens = h('span', { class: 'lens', 'aria-hidden': 'true' });
    nav = h('nav', { class: 'nav', 'aria-label': 'Разделы', style: '--n:' + tabs.length }, lens, tabs.map(function (t) {
      return h('button', { class: 'tab' + (t[0] === current ? ' on' : ''), 'data-tab': t[0], onclick: function () { show(t[0]); } },
        Zo.line(t[2]), h('span', null, t[1]));
    }));
    document.body.append(nav);
    nav.addEventListener('click', function () { setCompact(false); }, true);
    document.addEventListener('scroll', onScroll, true);
  }

  /** Навигация есть только если открыт хотя бы один раздел сверх расписания. */
  function setAccess(showJournal, showAnnounce) {
    var tabs = tabsFor(showJournal, showAnnounce);
    var next = tabs.map(function (t) { return t[0]; });
    var same = next.length === visible.length && next.every(function (v, i) { return v === visible[i]; });
    visible = next;
    var hasNav = tabs.length > 1;
    document.body.classList.toggle('has-nav', hasNav);
    if (!hasNav) {
      show('schedule');
      if (nav) { nav.remove(); nav = null; }
      return;
    }
    if (!nav || !same) {
      if (visible.indexOf(current) < 0) current = 'schedule';
      build(tabs);
      show(current);
    }
  }

  function headman(flag) { setAccess(flag, false); }

  function boot() {
    panes.schedule = document.getElementById('pane-schedule');
    panes.journal = document.getElementById('pane-journal');
    panes.announce = document.getElementById('pane-announce');
    Zo.schedule.boot(panes.schedule);
  }

  Zo.shell = { headman: headman, setAccess: setAccess, show: show };
  boot();
})();
