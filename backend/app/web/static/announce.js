/* Оповещение от имени бота: текст (Rich Markdown или обычный), картинки и опциональный закреп. */
(function () {
  'use strict';
  var Zo = (window.Zo = window.Zo || {});
  var h = Zo.h;

  var MAX_PHOTOS = 10, MAX_PHOTO_BYTES = 5 * 1024 * 1024, MAX_TEXT = 32000;
  var ALLOWED = { 'image/jpeg': 1, 'image/png': 1, 'image/webp': 1 };

  var S = { text: '', photos: [], pin: false, rich: true, busy: false, error: '', status: null };
  var root = null, mounted = false;
  var textarea, countEl, photoList, photoCount, fileInput, errorEl, statusEl, sendBtn, richBtn, pinBtn;

  function clearPhotos() {
    S.photos.forEach(function (item) { URL.revokeObjectURL(item.url); });
    S.photos = [];
  }

  function formatMode(mode) {
    if (mode === 'rich') return 'Rich Markdown';
    if (mode === 'fallback') return 'обычным сообщением (Telegram отклонил Rich Markdown)';
    return 'обычным сообщением';
  }

  function updateControls() {
    if (!mounted) return;
    var len = S.text.length;
    countEl.textContent = len ? len + ' / ' + MAX_TEXT : '';
    countEl.classList.toggle('warn', !S.rich && S.photos.length > 0 && len > 1024);
    photoCount.textContent = S.photos.length ? S.photos.length + ' / ' + MAX_PHOTOS : '';
    richBtn.setAttribute('aria-checked', String(S.rich));
    pinBtn.setAttribute('aria-checked', String(S.pin));
    errorEl.textContent = S.error;
    var canSend = !S.busy && (!!S.text.trim() || S.photos.length > 0);
    sendBtn.disabled = !canSend;
    var label = S.busy ? 'Отправляю…' : S.pin ? 'Отправить и закрепить' : 'Отправить';
    sendBtn.lastChild.textContent = label;
    renderStatus();
  }

  function renderStatus() {
    if (!S.status) { statusEl.replaceChildren(); statusEl.hidden = true; return; }
    statusEl.hidden = false;
    statusEl.className = 'an-status' + (S.status.warn ? ' warn' : '');
    Zo.fill(statusEl, [
      h('span', { class: 'an-status-t' }, S.status.title),
      S.status.detail ? h('span', { class: 'an-status-d' }, S.status.detail) : null,
    ]);
  }

  function renderPhotos() {
    if (!mounted) return;
    if (!S.photos.length) { photoList.replaceChildren(); photoList.hidden = true; return; }
    photoList.hidden = false;
    Zo.fill(photoList, S.photos.map(function (item, idx) {
      return h('div', { class: 'an-thumb' },
        h('img', { src: item.url, alt: item.file.name || 'Картинка ' + (idx + 1) }),
        h('button', {
          type: 'button',
          class: 'an-thumb-del',
          'aria-label': 'Убрать картинку ' + (idx + 1),
          onclick: function () {
            URL.revokeObjectURL(item.url);
            S.photos.splice(idx, 1);
            S.error = '';
            renderPhotos();
            updateControls();
          },
        }, Zo.icon('x')));
    }));
  }

  function addFiles(list) {
    var files = Array.prototype.slice.call(list || []);
    if (!files.length) return;
    S.error = '';
    S.status = null;
    for (var i = 0; i < files.length; i++) {
      var file = files[i];
      if (S.photos.length >= MAX_PHOTOS) {
        S.error = 'Можно прикрепить не больше ' + MAX_PHOTOS + ' картинок.';
        break;
      }
      if (file.type && !ALLOWED[file.type]) {
        S.error = 'Поддерживаются только JPEG, PNG и WEBP.';
        continue;
      }
      if (file.size > MAX_PHOTO_BYTES) {
        S.error = 'Каждая картинка должна быть не больше 5 МБ.';
        continue;
      }
      S.photos.push({ file: file, url: URL.createObjectURL(file) });
    }
    fileInput.value = '';
    renderPhotos();
    updateControls();
  }

  async function submit() {
    if (S.busy) return;
    var text = S.text.trim();
    if (!text && !S.photos.length) {
      S.error = 'Введите текст или прикрепите картинку.';
      updateControls();
      return;
    }
    S.busy = true;
    S.error = '';
    S.status = null;
    updateControls();

    var form = new FormData();
    form.append('text', S.text);
    form.append('pin', S.pin ? '1' : '0');
    form.append('rich', S.rich ? '1' : '0');
    S.photos.forEach(function (item) { form.append('photos', item.file, item.file.name || 'photo.jpg'); });

    try {
      var res = await Zo.api.announce(form);
      Zo.haptic('success');
      var warn = res.pin_failed > 0 || (res.errors && res.errors.length > 0) || res.mode === 'fallback';
      var parts = ['Режим: ' + formatMode(res.mode)];
      if (res.pin_failed > 0) parts.push('не удалось закрепить в ' + res.pin_failed + ' ч.');
      if (res.errors && res.errors.length > 0) parts.push('ошибок: ' + res.errors.length);
      S.status = {
        title: 'Отправлено: ' + res.sent + ' из ' + res.total,
        detail: parts.join(' · '),
        warn: warn,
      };
      S.text = '';
      textarea.value = '';
      clearPhotos();
      renderPhotos();
      S.pin = false;
      Zo.sheets.toast('Оповещение отправлено');
    } catch (e) {
      S.error = e.message || 'Не удалось отправить оповещение.';
      Zo.haptic('warning');
    } finally {
      S.busy = false;
      updateControls();
    }
  }

  function makeSwitch(title, note, checked, onToggle) {
    var btn = h('button', {
      type: 'button',
      class: 'switch',
      role: 'switch',
      'aria-checked': String(checked),
      onclick: function () {
        Zo.haptic('select');
        onToggle();
        updateControls();
      },
    },
    h('span', { class: 'sw' }, h('i')),
    h('span', { class: 'sw-t' }, title, h('small', null, note)));
    return btn;
  }

  function build() {
    textarea = h('textarea', {
      class: 'an-text',
      rows: 7,
      maxlength: MAX_TEXT,
      placeholder: 'Текст оповещения…\nМожно использовать Markdown: **жирный**, # заголовок, - список, | таблица |, ||спойлер||',
      oninput: function () { S.text = textarea.value; S.error = ''; S.status = null; updateControls(); },
    });
    countEl = h('span', { class: 'an-count mono' });
    photoCount = h('span', { class: 'an-count mono' });
    photoList = h('div', { class: 'an-thumbs', hidden: true });
    fileInput = h('input', {
      type: 'file',
      accept: 'image/jpeg,image/png,image/webp',
      multiple: true,
      hidden: true,
      onchange: function () { addFiles(fileInput.files); },
    });
    errorEl = h('div', { class: 'err', role: 'alert' });
    statusEl = h('div', { class: 'an-status', role: 'status', hidden: true });

    richBtn = makeSwitch(
      'Rich Markdown',
      'Заголовки, таблицы, списки, спойлеры; без разметки — обычное сообщение',
      S.rich,
      function () { S.rich = !S.rich; }
    );
    pinBtn = makeSwitch(
      'Закрепить в чате',
      'Тихо закрепит сообщение в группах (по умолчанию выключено)',
      S.pin,
      function () { S.pin = !S.pin; }
    );
    sendBtn = h('button', { type: 'button', class: 'btn wide an-send', onclick: submit }, Zo.icon('send'), 'Отправить');

    var help = h('details', { class: 'an-help' },
      h('summary', null, 'Подсказка по Rich Markdown'),
      h('div', { class: 'an-help-body mono' },
        h('div', null, '**жирный**  *курсив*  ~~зачёркнутый~~'),
        h('div', null, '`код`  ==выделение==  ||спойлер||'),
        h('div', null, '# Заголовок  > цитата  ---'),
        h('div', null, '- пункт  1. нумерация  - [x] задача'),
        h('div', null, '| Колонка 1 | Колонка 2 |'),
        h('div', null, '[ссылка](https://t.me/)  $$x^2 + y^2$$'),
        h('div', null, '<details><summary>Раскрыть</summary>Текст</details>')));

    var card = h('div', { class: 'an-card' },
      h('div', { class: 'an-head-row' },
        h('label', { class: 'an-label' }, 'Сообщение'),
        countEl),
      textarea,
      h('div', { class: 'an-media-bar' },
        h('button', {
          type: 'button',
          class: 'btn ghost an-attach',
          onclick: function () { fileInput.click(); },
        }, Zo.icon('plus'), 'Картинки'),
        photoCount),
      fileInput,
      photoList,
      help);

    Zo.fill(root, [
      h('div', { class: 'top an-top' },
        h('div', { class: 'head-main' },
          h('div', { class: 'head-row' },
            h('h1', null, 'Оповещение'),
            h('span', { class: 'grp' }, 'от бота')),
          h('div', { class: 'sub' }, 'Уйдёт во все рабочие группы'))),
      h('main', { class: 'an-body' },
        card,
        richBtn,
        pinBtn,
        statusEl,
        errorEl,
        sendBtn),
    ]);
    mounted = true;
    renderPhotos();
    updateControls();
  }

  function setActive(on) {
    if (!on) return;
    if (!root) root = document.getElementById('pane-announce');
    if (root && !mounted) build();
  }

  Zo.announce = { setActive: setActive, state: S };
})();
