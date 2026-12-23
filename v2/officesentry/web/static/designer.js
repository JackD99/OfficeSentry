/* The report design editor (web/designs.py, design_editor.html). No dependencies.
 * The document lives in `doc`; every change redraws the layout list, saves after a short pause (JSON,
 * with the CSRF token) and reloads the preview on a real tenant. Blocks are dragged in from the palette
 * and reordered by drag, with buttons for the same (keyboards, phones). A small screen shows the layout or the
 * preview, and on a phone the palette opens as a list for the place a block should go. Every change can be undone
 * (the Undo and Redo buttons, Ctrl+Z and Ctrl+Shift+Z outside a text box). The preview is the report page
 * in an iframe (scaled to fit by app.js); clicking a block there opens its settings here. */
(function () {
  var root = document.getElementById('designer');
  if (!root) return;
  var data = JSON.parse(document.getElementById('designer-data').textContent);
  var doc = data.doc, widgets = {}, MAX_BLOCKS = data.max_blocks;
  data.palette.forEach(function (g) { g.widgets.forEach(function (w) { widgets[w.key] = w; }); });
  var icons = {};
  var iconTemplate = document.getElementById('designer-icons');
  if (iconTemplate) iconTemplate.content.querySelectorAll('[data-icon]').forEach(function (s) { icons[s.dataset.icon] = s.innerHTML; });
  var token = root.querySelector('input[name=csrf_token]');
  var list = document.getElementById('layout-list'), empty = document.getElementById('layout-empty');
  var status = document.getElementById('designer-status'), preview = document.getElementById('preview');
  var countEl = document.getElementById('block-count');
  var undoBtn = document.getElementById('undo'), redoBtn = document.getElementById('redo');
  var selected = null;  // the open block
  // What just happened, said where it happened with its Undo: { id, words } on a card that moved, { at, words } in the
  // place a card was removed from. Gone at the next change.
  var just = null;
  var saveTimer = null, saving = false, dirty = false, seq = 0;
  var notice = '';  // said once the change is saved ("Saved. Removed Key figures.")

  var phone = window.matchMedia('(max-width: 760px)');    // the palette is a list that opens on request
  var narrow = window.matchMedia('(max-width: 1180px)');  // the layout and the preview take turns

  function uid() { seq += 1; return (Date.now().toString(36) + seq.toString(36)).slice(-10); }
  function el(tag, cls, text) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined) e.textContent = text;
    return e;
  }
  function blockAt(id) { for (var i = 0; i < doc.blocks.length; i++) if (doc.blocks[i].id === id) return i; return -1; }
  function defaults(w) {
    var s = {};
    w.fields.forEach(function (f) { s[f.key] = Array.isArray(f.default) ? f.default.slice() : f.default; });
    return s;
  }
  // A number box's value within its field's range. 0 is kept (several fields say what 0 does); only an empty
  // or unreadable box falls back to the default.
  function inRange(f, text) {
    var n = parseInt(text, 10);
    if (isNaN(n)) n = f.default == null ? f.min : f.default;
    return Math.max(f.min, Math.min(f.max, n));
  }
  function summary(b) {
    var w = widgets[b.kind], parts = [];
    if (b.settings.heading && w.fields.some(function (f) { return f.key === 'heading'; })) parts.push(b.settings.heading);
    w.fields.forEach(function (f) {
      var v = b.settings[f.key];
      if (f.key === 'heading' || f.type === 'textarea' || f.type === 'checkbox') return;
      if (f.type === 'select') { var o = f.options.filter(function (x) { return String(x[0]) === String(v); })[0]; if (o && f.key !== 'style') parts.push(o[1]); }
      else if (f.type === 'multiselect' && Array.isArray(v) && v.length && v.length < f.options.length) {
        parts.push(f.options.filter(function (x) { return v.indexOf(x[0]) !== -1; }).map(function (x) { return x[1]; }).join(', '));
      }
    });
    return parts.join(' · ');
  }
  // What a block is called where its card isn't in sight (its buttons' labels, where a drop will land). Blocks of
  // one kind are told apart by what they're set to, or by number when that's the same too.
  function blockName(b) {
    var title = widgets[b.kind].title;
    var alike = doc.blocks.filter(function (x) { return x.kind === b.kind; });
    if (alike.length < 2) return title;
    var sub = summary(b);
    if (sub && alike.filter(function (x) { return summary(x) === sub; }).length === 1) return title + ' (' + sub + ')';
    return title + ' ' + (alike.indexOf(b) + 1);
  }
  // A place in the order in words: which block it follows, then the position ("After Key figures", ", position 2 of 6").
  function placeWords(before, after, at, total) {
    return [before ? 'After ' + blockName(before) : after ? 'Before ' + blockName(after) : 'First block',
            ', position ' + (at + 1) + ' of ' + total];
  }

  // -- Undo and redo ---------------------------------------------------------------------------------
  // A snapshot of the document is kept before each change, with the block it changed. Typing in one box is one
  // step, not a letter each.
  var past = [], future = [], lastKey = null, lastAt = 0, LIMIT = 100;
  function snapshot() { return JSON.stringify({ settings: doc.settings, blocks: doc.blocks }); }
  function remember(id, key) {
    var now = Date.now();
    if (key && key === lastKey && now - lastAt < 1500) { lastAt = now; return; }
    lastKey = key || null; lastAt = now;
    past.push({ doc: snapshot(), id: id || null });
    if (past.length > LIMIT) past.shift();
    future = [];
    historyButtons();
  }
  function historyButtons() {
    if (undoBtn) undoBtn.disabled = !past.length;
    if (redoBtn) redoBtn.disabled = !future.length;
  }
  function travel(from, to) {
    if (!from.length) return;
    var step = from.pop(), s = JSON.parse(step.doc), was = blockAt(step.id), pressed = document.activeElement;
    to.push({ doc: snapshot(), id: step.id });
    doc.settings = s.settings; doc.blocks = s.blocks;
    lastKey = null;
    if (selected !== null && blockAt(selected) === -1) selected = null;
    syncCover();
    changed(true);
    historyButtons();
    // The button pressed keeps the focus while it can be pressed again. From the keyboard, the block that came
    // back or changed gets it (or the one now in its place).
    if (pressed === undoBtn || pressed === redoBtn) {
      if (pressed.disabled) (pressed === undoBtn ? redoBtn : undoBtn).focus();
    } else if (step.id) focusBlock(step.id, null, was);
  }
  function undo() { travel(past, future); }
  function redo() { travel(future, past); }
  if (undoBtn) undoBtn.addEventListener('click', undo);
  if (redoBtn) redoBtn.addEventListener('click', redo);
  document.addEventListener('keydown', function (e) {
    if (!(e.ctrlKey || e.metaKey) || e.altKey) return;
    var k = e.key.toLowerCase();
    if (k !== 'z' && k !== 'y') return;
    var t = e.target;
    // A text box keeps its own undo for what's being typed.
    if (t && (t.tagName === 'TEXTAREA' || (t.tagName === 'INPUT' && /^(text|search|number)$/.test(t.type)))) return;
    e.preventDefault();
    if (k === 'y' || e.shiftKey) redo(); else undo();
  });

  // -- Drawing the layout list ---------------------------------------------------------------------
  // A choice of a few values (Per row: 2, 3 or 4; Width) is a row of buttons rather than a box to type in.
  function segmented(name, label, options, value, onChange, help) {
    var wrap = el('fieldset', 'seg-field');
    wrap.appendChild(el('legend', '', label));
    var seg = el('span', 'seg sm');
    options.forEach(function (o) {
      var lab = el('label'), r = el('input');
      r.type = 'radio'; r.name = name; r.value = o[0]; r.id = name + '-' + o[0]; r.checked = String(o[0]) === String(value);
      r.addEventListener('change', function () { if (r.checked) onChange(o[0]); });
      lab.appendChild(r); lab.appendChild(el('span', '', o[1])); seg.appendChild(lab);
    });
    wrap.appendChild(seg);
    if (help) wrap.appendChild(el('span', 'hint', help));
    return wrap;
  }

  function field(b, f) {
    var wrap = el('label'), id = 'f-' + b.id + '-' + f.key, v = b.settings[f.key];
    if (f.type === 'checkbox') {
      wrap.className = 'check';
      var c = el('input'); c.type = 'checkbox'; c.id = id; c.checked = !!v;
      c.addEventListener('change', function () { remember(b.id); b.settings[f.key] = c.checked; changed(false); });
      wrap.appendChild(c); wrap.appendChild(document.createTextNode(' ' + f.label));
      return wrap;
    }
    if (f.type === 'number' && f.max - f.min <= 4) {
      var values = [];
      for (var n = f.min; n <= f.max; n++) values.push([n, String(n)]);
      return segmented(id, f.label, values, v, function (value) {
        remember(b.id); b.settings[f.key] = value; changed(false);
      }, f.help);
    }
    wrap.appendChild(document.createTextNode(f.label));
    var input;
    if (f.type === 'multiselect') {
      wrap = el('fieldset', 'multi');
      wrap.appendChild(el('legend', '', f.label));
      f.options.forEach(function (o) {
        var lab = el('label', 'check'), c = el('input');
        c.type = 'checkbox'; c.value = o[0]; c.checked = (v || []).indexOf(o[0]) !== -1;
        c.addEventListener('change', function () {
          var chosen = [];
          wrap.querySelectorAll('input:checked').forEach(function (x) { chosen.push(x.value); });
          remember(b.id); b.settings[f.key] = chosen; changed(false);
        });
        lab.appendChild(c); lab.appendChild(document.createTextNode(' ' + o[1])); wrap.appendChild(lab);
      });
    } else if (f.type === 'select') {
      input = el('select');
      if (v && !f.options.some(function (o) { return String(o[0]) === String(v); })) {
        // A choice the editor no longer offers (an add-on's report while it's off) stays chosen until changed.
        var kept = el('option', '', 'Not available'); kept.value = v; kept.selected = true; input.appendChild(kept);
      }
      f.options.forEach(function (o) { var op = el('option', '', o[1]); op.value = o[0]; if (String(o[0]) === String(v)) op.selected = true; input.appendChild(op); });
    } else if (f.type === 'textarea') {
      input = el('textarea'); input.rows = 5; input.value = v || '';
    } else {
      input = el('input'); input.type = f.type === 'number' ? 'number' : 'text'; input.value = v == null ? '' : v;
      if (f.type === 'number') { input.min = f.min; input.max = f.max; } else input.maxLength = f.type === 'text' ? 200 : 4000;
    }
    if (input) {
      input.id = id;
      input.addEventListener(input.tagName === 'SELECT' ? 'change' : 'input', function () {
        remember(b.id, input.tagName === 'SELECT' ? null : id);
        b.settings[f.key] = f.type === 'number' ? inRange(f, input.value) : input.value;
        changed(false);
      });
      // Leaving a number box shows what was kept (a number past its range is saved as the nearest end).
      if (f.type === 'number') input.addEventListener('change', function () { input.value = b.settings[f.key]; });
      wrap.appendChild(input);
    }
    if (f.help) wrap.appendChild(el('span', 'hint', f.help));
    return wrap;
  }

  function iconButton(icon, title, label, fn, disabled) {
    var btn = el('button', 'sm ghost icon-btn'); btn.type = 'button'; btn.title = title; btn.setAttribute('aria-label', label);
    btn.dataset.act = icon;
    btn.innerHTML = icons[icon] || '';
    if (disabled) btn.disabled = true;
    btn.addEventListener('click', function (e) { e.stopPropagation(); fn(); });
    return btn;
  }

  function setWidth(b, width) {
    if (b.width === width) return;
    remember(b.id); b.width = width; changed(true);
  }

  function card(b, i) {
    var w = widgets[b.kind], half = b.width === 'half';
    var li = el('li', 'layout-card' + (b.id === selected ? ' selected' : '') + (just && just.id === b.id ? ' moved' : '') + (half ? ' half' : ''));
    li.dataset.id = b.id; li.draggable = true;
    var head = el('div', 'layout-head');
    var grip = el('span', 'layout-grip'); grip.setAttribute('aria-hidden', 'true'); grip.innerHTML = gripSvg; head.appendChild(grip);
    var open = el('button', 'layout-open'); open.type = 'button'; open.setAttribute('aria-expanded', b.id === selected ? 'true' : 'false');
    open.appendChild(el('span', 'layout-title', w.title));
    var sub = summary(b); if (sub) open.appendChild(el('span', 'layout-sub', sub));
    if (half) open.appendChild(el('span', 'layout-width', 'Half width'));
    open.addEventListener('click', function () { select(b.id === selected ? null : b.id); });
    head.appendChild(open);
    var actions = el('div', 'layout-actions'), name = ': ' + blockName(b);
    actions.appendChild(iconButton('up', 'Move up', 'Move up' + name, function () { move(b.id, i - 1); }, i === 0));
    actions.appendChild(iconButton('down', 'Move down', 'Move down' + name, function () { move(b.id, i + 1); }, i === doc.blocks.length - 1));
    if (w.halfable) {
      var widthBtn = iconButton('half', half ? 'Half width: press for full width' : 'Make it half width, beside the next block',
                                'Half width' + name, function () { setWidth(b, half ? 'full' : 'half'); });
      widthBtn.setAttribute('aria-pressed', half ? 'true' : 'false');
      actions.appendChild(widthBtn);
    }
    actions.appendChild(iconButton('copy', 'Duplicate', 'Duplicate' + name, function () {
      if (full()) return;
      var copy = JSON.parse(JSON.stringify(b)); copy.id = uid();
      remember(copy.id); doc.blocks.splice(i + 1, 0, copy); selected = copy.id; changed(true);
      focusBlock(copy.id);
    }));
    actions.appendChild(iconButton('close', 'Remove (Undo brings it back)', 'Remove' + name, function () {
      remember(b.id); doc.blocks.splice(i, 1); if (selected === b.id) selected = null;
      changed(true, { at: i, words: 'Removed ' + w.title + '.' });
      notice = 'Saved. Removed ' + w.title + '.';
    }));
    head.appendChild(actions);
    li.appendChild(head);
    if (just && just.id === b.id) li.appendChild(undoLine('p'));
    if (b.id === selected) {
      var settings = el('div', 'layout-settings');
      if (!w.fields.length && !w.halfable) settings.appendChild(el('p', 'hint m0', w.description));
      w.fields.forEach(function (f) { settings.appendChild(field(b, f)); });
      if (w.halfable) {
        settings.appendChild(segmented('w-' + b.id, 'Width', [['full', 'Full width'], ['half', 'Half width']], b.width || 'full',
          function (value) { setWidth(b, value); }, 'Two half-width blocks in a row sit side by side.'));
      }
      if (doc.blocks.length > 1) settings.appendChild(positions(b, i));
      li.appendChild(settings);
    }
    return li;
  }

  function undoLine(tag) {
    var line = el(tag, 'layout-just', just.words + ' '), btn = el('button', 'link', 'Undo');
    btn.type = 'button'; btn.addEventListener('click', undo);
    line.appendChild(btn);
    return line;
  }

  // Moves an open block straight to a place, for long reports and for anyone who can't drag. The places are in the
  // words a drop uses.
  function positions(b, i) {
    var wrap = el('label', '', 'Position'), pick = el('select'), rest = doc.blocks.filter(function (x) { return x !== b; });
    pick.id = 'at-' + b.id;
    doc.blocks.forEach(function (_, n) {
      var words = placeWords(rest[n - 1], rest[n], n, doc.blocks.length);
      var o = el('option', '', (n + 1) + ' of ' + doc.blocks.length + ': ' + words[0].charAt(0).toLowerCase() + words[0].slice(1));
      o.value = n; o.selected = n === i; pick.appendChild(o);
    });
    pick.addEventListener('change', function () { move(b.id, Number(pick.value)); });
    wrap.appendChild(pick);
    return wrap;
  }

  // On a phone: a button above each block to add one there. Add block, below the list, adds at the end.
  function addHere(at) {
    var li = el('li', 'layout-add'), btn = el('button', 'layout-add-btn'), before = doc.blocks[at - 1];
    btn.type = 'button'; btn.innerHTML = icons.plus;
    btn.setAttribute('aria-label', 'Add a block ' + (before ? 'after ' + blockName(before) : 'at the start'));
    btn.addEventListener('click', function () { openChooser(at); });
    li.appendChild(btn);
    return li;
  }

  function cardOf(id) { return list.querySelector('.layout-card[data-id="' + id + '"]'); }
  // Puts the focus on a block's button (`act`, an icon's name) while it can be pressed, else on its title. With the
  // block gone, on the one now in its place, or on the empty layout's instructions.
  function focusBlock(id, act, was) {
    var li = cardOf(id), cards = list.querySelectorAll('.layout-card');
    if (!li) { li = cards[Math.max(0, Math.min(was || 0, cards.length - 1))]; act = null; }
    var target = !li ? empty : (act && li.querySelector('[data-act="' + act + '"]:not(:disabled)')) || li.querySelector('.layout-open');
    target.focus({ preventScroll: true });
    (li || empty).scrollIntoView({ block: 'nearest' });
  }

  // Redrawing replaces every card, so whatever had the focus inside one gets it back.
  function draw() {
    var had = document.activeElement, from = had && list.contains(had) ? had.closest('.layout-card') : null;
    var was = from ? Array.prototype.indexOf.call(list.querySelectorAll('.layout-card'), from) : -1;
    redraw();
    if (!from) return;
    var field = had.id && document.getElementById(had.id);
    if (field) field.focus({ preventScroll: true }); else focusBlock(from.dataset.id, had.dataset.act, was);
  }
  function redraw() {
    list.innerHTML = '';
    doc.blocks.forEach(function (b, i) {
      if (!widgets[b.kind]) return;
      if (just && just.at === i) list.appendChild(undoLine('li'));
      if (phone.matches) list.appendChild(addHere(i));
      list.appendChild(card(b, i));
    });
    if (just && just.at === doc.blocks.length) list.appendChild(undoLine('li'));
    empty.hidden = doc.blocks.length > 0;
    countEl.textContent = doc.blocks.length ? doc.blocks.length + (doc.blocks.length === 1 ? ' block' : ' blocks') +
      (doc.blocks.length >= MAX_BLOCKS ? ', the most a design holds' : '') : '';
    coverSub();
    markPreview();
  }

  function select(id, fromPreview) {
    selected = id; just = null;
    draw();
    if (id === null) return;
    var card = cardOf(id);
    if (card) {
      card.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
      if (fromPreview) { var open = card.querySelector('.layout-open'); if (open) open.focus({ preventScroll: true }); }
    }
    if (!fromPreview) scrollPreviewTo(id);
  }

  // Moves a block to a place in the finished order, counted from 0.
  function move(id, to) {
    var from = blockAt(id);
    if (from === -1 || to === from || to < 0 || to >= doc.blocks.length) return;
    remember(id);
    var b = doc.blocks.splice(from, 1)[0];
    doc.blocks.splice(to, 0, b);
    changed(true, { id: id, words: 'Moved to ' + (to + 1) + ' of ' + doc.blocks.length + '.' });
    notice = 'Saved. Moved to position ' + (to + 1) + ' of ' + doc.blocks.length + '.';
    cardOf(id).scrollIntoView({ block: 'nearest' });
  }
  // A design holds MAX_BLOCKS blocks (designs.MAX_BLOCKS): another is refused with a word, never dropped later.
  function full() {
    if (doc.blocks.length < MAX_BLOCKS) return false;
    say('A design holds ' + MAX_BLOCKS + ' blocks at most. Remove one to add another.', 'failed');
    return true;
  }
  function add(kind, at) {
    var w = widgets[kind]; if (!w || full()) return;
    var b = { id: uid(), kind: kind, width: 'full', settings: defaults(w) };
    remember(b.id);
    if (at === undefined) { var s = blockAt(selected); at = s === -1 ? doc.blocks.length : s + 1; }
    doc.blocks.splice(at, 0, b);
    selected = b.id;
    changed(true);
    focusBlock(b.id);
  }

  // -- Saving and the preview ----------------------------------------------------------------------
  var saveAgain = document.getElementById('save-again');
  function say(text, cls) { status.textContent = text; status.className = 'designer-status' + (cls ? ' ' + cls : ''); }
  function coverSub() {
    var title = doc.settings.title || document.getElementById('design-name').value;
    document.getElementById('cover-sub').textContent = title + (doc.settings.cover === 'compact' ? ' · band on page one' : '');
  }
  // `blocks`: the list of blocks changed too, not only a setting. `what`: what just happened, for `just`.
  function changed(blocks, what) {
    dirty = true; notice = '';
    if (blocks) { just = what || null; draw(); } else coverSub();
    say('Unsaved changes', 'pending');
    clearTimeout(saveTimer);
    saveTimer = setTimeout(save, 700);
  }
  function save() {
    if (saving) { dirty = true; return; }
    clearTimeout(saveTimer);
    saving = true; dirty = false;
    say('Saving…', 'pending');
    var body = { settings: doc.settings, blocks: doc.blocks, name: document.getElementById('design-name').value,
                 description: document.getElementById('design-description').value };
    fetch(root.dataset.save, { method: 'POST', credentials: 'same-origin', body: JSON.stringify(body),
                               headers: { 'Content-Type': 'application/json', 'Accept': 'application/json',
                                          'X-CSRFToken': token ? token.value : '' } })
      .then(function (r) {
        if (r.ok) return r.json();
        // A save the portal refuses (its answer says why) isn't tried again; anything else is.
        return r.json().catch(function () { return {}; }).then(function (answer) {
          var e = new Error(r.status); e.refused = answer.error; throw e;
        });
      })
      .then(function () {
        saving = false; saveAgain.hidden = true;
        if (dirty) { save(); return; }
        say(notice || 'Saved');
        reloadPreview();
      })
      .catch(function (e) {
        saving = false; dirty = true;  // not stored: leaving the page still asks first
        saveAgain.hidden = false;
        if (e && e.refused) { say(e.refused, 'failed'); return; }
        say("Couldn't save. Trying again…", 'failed');
        saveTimer = setTimeout(save, 4000);
      });
  }

  saveAgain.addEventListener('click', function () { status.tabIndex = -1; status.focus(); save(); });

  // The client picked to preview, as a number: it only ever goes into a URL as one.
  function tenantId() {
    var pick = document.getElementById('preview-tenant');
    return pick ? parseInt(pick.value, 10) || 0 : 0;
  }

  // The preview reloads into a second frame that replaces the first once it has loaded at the same
  // scroll position, so the page doesn't flash white and jump back to the top on every change. If it can't be
  // drawn, the last one stays with a note: the design is saved, only its picture is old.
  var loading = null, slow = null, previewNote = document.getElementById('preview-note'), previewAgain = document.getElementById('preview-again');
  function notePreview(text, failed) {
    clearTimeout(slow);
    if (!previewNote) return;
    previewNote.textContent = text || previewNote.dataset.ready;
    previewAgain.hidden = !failed;
  }
  function reloadPreview() {
    if (!preview || !data.tenant) return;
    if (loading) loading.remove();  // an older change's preview, still on its way
    clearTimeout(slow);
    slow = setTimeout(function () { notePreview('Updating…'); }, 400);
    var y = 0;
    try { y = preview.contentWindow.scrollY; } catch (e) { y = 0; }
    var next = preview.cloneNode(false);
    next.removeAttribute('id');
    next.classList.add('loading');
    next.src = root.dataset.preview + '?tenant=' + tenantId() + '&v=' + Date.now();
    loading = next;
    next.addEventListener('load', function () {
      if (loading !== next) return;
      loading = null;
      var drawn = false;
      try { drawn = next.contentDocument.body.classList.contains('report'); } catch (e) {}  // not an error or sign-in page
      if (!drawn) { next.remove(); notePreview("Saved, but the preview couldn't be refreshed: it's out of date.", true); return; }
      notePreview('');
      try { next.contentWindow.scrollTo(0, y); } catch (e) {}
      var old = preview;
      next.id = 'preview'; next.classList.remove('loading');
      preview = next;
      if (old.parentNode) old.parentNode.removeChild(old);
      wirePreview();
    }, { once: true });
    preview.parentNode.appendChild(next);
  }
  if (previewAgain) previewAgain.addEventListener('click', reloadPreview);
  function previewDoc() { try { return preview.contentDocument; } catch (e) { return null; } }
  function scrollPreviewTo(id) {
    var d = previewDoc(); if (!d || !id) return;
    var target = d.getElementById('b' + id);
    if (target) preview.contentWindow.scrollTo({ top: target.getBoundingClientRect().top + preview.contentWindow.scrollY - 16, behavior: 'smooth' });
  }
  function markPreview() {
    var d = previewDoc(); if (!d || !d.body) return;
    d.querySelectorAll('.is-selected').forEach(function (x) { x.classList.remove('is-selected'); });
    var target = selected && d.getElementById('b' + selected);
    if (target) target.classList.add('is-selected');
  }
  // Clicking the preview picks the block under the pointer (or the cover); its links don't navigate.
  function wirePreview() {
    var d = previewDoc(); if (!d || !d.body || d.body.dataset.wired || d.location.href === 'about:blank') return;
    d.body.dataset.wired = '1';
    d.body.classList.add('editable');
    d.addEventListener('click', function (e) {
      if (e.target.closest('a')) e.preventDefault();
      var hit = e.target.closest('.block[id], .block-note[id]');
      if (hit && hit.id.charAt(0) === 'b' && blockAt(hit.id.slice(1)) !== -1) { show('layout'); select(hit.id.slice(1), true); return; }
      if (e.target.closest('.cover')) { show('layout'); openCover(true); }
    });
    markPreview();
  }
  if (preview) {
    preview.addEventListener('load', wirePreview, { once: true });
    if (previewDoc() && previewDoc().readyState === 'complete') wirePreview();
  }

  // -- Small screens ---------------------------------------------------------------------------------
  // The layout and the preview take turns (CSS reads data-view below 1180px); each comes back where it was left.
  var views = root.querySelectorAll('[data-show]'), leftAt = {};
  function show(view) {
    var from = root.dataset.view;
    if (view === from) return;
    leftAt[from] = window.scrollY;
    root.dataset.view = view;
    views.forEach(function (v) { v.setAttribute('aria-pressed', v.dataset.show === view ? 'true' : 'false'); });
    if (narrow.matches) window.scrollTo(0, leftAt[view] || 0);
  }
  views.forEach(function (v) { v.addEventListener('click', function () { show(v.dataset.show); }); });
  // Undo and the save status go in the bar that stays in view.
  var saveBox = document.getElementById('designer-save'), saveHome = saveBox.nextElementSibling;
  function placeSaveBox() {
    if (narrow.matches) document.getElementById('designer-foot').appendChild(saveBox);
    else saveHome.parentNode.insertBefore(saveBox, saveHome);
  }
  narrow.addEventListener('change', placeSaveBox);
  placeSaveBox();

  // The palette, opened as a list for one place in the order. Cancel goes back to the button that opened it.
  var chooser = document.getElementById('block-chooser'), palette = document.querySelector('.designer-palette'), chooserAt = 0;
  function openChooser(at) {
    if (full()) return;
    chooserAt = at;
    document.getElementById('chooser-place').textContent = placeWords(doc.blocks[at - 1], doc.blocks[at], at, doc.blocks.length + 1).join('');
    search.value = ''; filterPalette();
    chooser.appendChild(palette);
    chooser.showModal();
    palette.scrollTop = 0;
  }
  chooser.addEventListener('close', function () { root.querySelector('.designer-body').prepend(palette); });
  document.getElementById('chooser-close').addEventListener('click', function () { chooser.close(); });
  document.getElementById('add-end').addEventListener('click', function () { openChooser(doc.blocks.length); });
  phone.addEventListener('change', function () { if (chooser.open) chooser.close(); draw(); });
  palette.addEventListener('click', function (e) {
    var item = e.target.closest('.palette-item');
    if (chooser.open) {  // the whole row adds, not only its button
      if (item) { chooser.close(); add(item.dataset.kind, chooserAt); }
    } else if (item && e.target.closest('.palette-add')) add(item.dataset.kind);
  });

  // -- Drag and drop ---------------------------------------------------------------------------------
  // The cards stay where they are during a drag. The line that shows where the block will go lies over the gap
  // between two of them and takes no room, so a pointer position means one place, whichever way it got there.
  // `slot` is that place in the finished order: the line, its words and the drop all use it.
  var layout = document.querySelector('.designer-layout');
  var marker = el('div', 'layout-marker'), markerName = el('span', 'layout-marker-name'), markerPlace = el('span', 'layout-marker-place');
  var markerText = el('span', 'layout-marker-text');
  markerText.setAttribute('role', 'status');
  markerText.appendChild(markerName); markerText.appendChild(markerPlace);
  marker.appendChild(markerText); marker.hidden = true;
  layout.appendChild(marker);
  var dragging = null, slot = null;
  // The cards a dragged block can go between: every one but itself.
  function others() {
    return Array.prototype.filter.call(list.querySelectorAll('.layout-card'), function (c) { return c.dataset.id !== dragging.id; });
  }
  function slotAt(y) {
    return others().filter(function (c) { var r = c.getBoundingClientRect(); return y >= r.top + r.height / 2; }).length;
  }
  function showMarker(y) {
    var next = slotAt(y), cards = others(), before = cards[next - 1], after = cards[next];
    var stays = !!dragging.id && next === blockAt(dragging.id), top = layout.getBoundingClientRect().top + layout.clientTop;
    var at;
    if (stays) at = cardOf(dragging.id).getBoundingClientRect().top;
    else if (before && after && before.nextElementSibling === after) at = (before.getBoundingClientRect().bottom + after.getBoundingClientRect().top) / 2;
    else if (after) at = after.getBoundingClientRect().top - 4;
    else if (before) at = before.getBoundingClientRect().bottom + 4;
    else at = list.getBoundingClientRect().top;
    marker.style.top = Math.round(at - top) + 'px';
    marker.classList.toggle('stays', stays);
    marker.hidden = false;
    if (next === slot) return;
    slot = next;
    var words = placeWords(before && doc.blocks[blockAt(before.dataset.id)], after && doc.blocks[blockAt(after.dataset.id)], next, cards.length + 1);
    markerName.textContent = stays ? 'Stays here' : words[0];
    markerPlace.textContent = words[1];
  }
  function hideMarker() { marker.hidden = true; slot = null; }
  // However a drag ends (dropped, cancelled with Escape, let go elsewhere), nothing of it stays behind.
  function endDrag() {
    dragging = null; hideMarker();
    list.querySelectorAll('.dragging').forEach(function (c) { c.classList.remove('dragging'); });
  }
  document.querySelectorAll('.palette-item').forEach(function (item) {
    item.addEventListener('dragstart', function (e) {
      dragging = { kind: item.dataset.kind };
      e.dataTransfer.setData('text/plain', 'new:' + item.dataset.kind);
      e.dataTransfer.effectAllowed = 'copy';
    });
    item.addEventListener('dragend', endDrag);
  });
  // A card is dragged by its head. In its settings, dragging selects text.
  list.addEventListener('mousedown', function (e) {
    var li = e.target.closest('.layout-card');
    if (li) li.draggable = !e.target.closest('.layout-settings');
  });
  list.addEventListener('dragstart', function (e) {
    var li = e.target.closest && e.target.closest('.layout-card');
    if (!li) return;
    dragging = { id: li.dataset.id };
    e.dataTransfer.setData('text/plain', 'move:' + li.dataset.id);
    e.dataTransfer.effectAllowed = 'move';
    li.classList.add('dragging');
  });
  list.addEventListener('dragend', endDrag);
  layout.addEventListener('dragover', function (e) {
    if (!dragging) return;
    e.preventDefault();
    e.dataTransfer.dropEffect = dragging.kind ? 'copy' : 'move';
    showMarker(e.clientY);
  });
  layout.addEventListener('drop', function (e) {
    if (!dragging) return;
    e.preventDefault();
    showMarker(e.clientY);
    var what = dragging, to = slot;
    endDrag();  // first: the dragged card is redrawn, so its own dragend never gets here
    if (what.kind) { add(what.kind, to); return; }
    if (to !== blockAt(what.id)) { move(what.id, to); focusBlock(what.id); }
  });
  layout.addEventListener('dragleave', function (e) { if (!layout.contains(e.relatedTarget)) hideMarker(); });

  // -- Finding a block -------------------------------------------------------------------------------
  var search = document.getElementById('palette-search');
  function filterPalette() {
    var words = search.value.toLowerCase().split(/\s+/).filter(Boolean), any = false;
    document.querySelectorAll('.palette-group').forEach(function (g) {
      var shown = 0;
      g.querySelectorAll('.palette-item').forEach(function (item) {
        var text = item.textContent.toLowerCase();
        var hit = words.every(function (w) { return text.indexOf(w) !== -1; });
        item.hidden = !hit; if (hit) shown += 1;
      });
      g.hidden = !shown; if (shown) any = true;
    });
    document.getElementById('palette-none').hidden = any;
  }
  search.addEventListener('input', filterPalette);

  // -- The cover, the options and the name ------------------------------------------------------------
  var coverToggle = document.getElementById('cover-toggle'), coverSettings = document.getElementById('cover-settings');
  function openCover(open) {
    coverSettings.hidden = !open; coverToggle.setAttribute('aria-expanded', open ? 'true' : 'false');
    if (open) document.getElementById('cover-card').scrollIntoView({ block: 'nearest', behavior: 'smooth' });
  }
  coverToggle.addEventListener('click', function () { openCover(coverSettings.hidden); });
  var bound = [];
  function bindCover(id, key, isCheck) {
    var input = document.getElementById(id);
    if (isCheck) input.addEventListener('change', function () { remember(); doc.settings[key] = input.checked; changed(false); });
    else input.addEventListener('input', function () { remember(null, 'cover-' + key); doc.settings[key] = input.value; changed(false); });
    bound.push(function () { if (isCheck) input.checked = !!doc.settings[key]; else input.value = doc.settings[key] || ''; });
  }
  bindCover('cover-title', 'title'); bindCover('cover-subtitle', 'subtitle');
  bindCover('cover-verdict', 'cover_verdict', true); bindCover('cover-contents', 'contents', true);
  bindCover('cover-notes', 'notes', true);
  var styles = document.querySelectorAll('input[name=cover-style]');
  styles.forEach(function (r) {
    r.addEventListener('change', function () {
      if (!r.checked) return;
      remember(); doc.settings.cover = r.value; syncCover(); changed(false);
    });
  });
  function syncCover() {
    bound.forEach(function (fn) { fn(); });
    var style = doc.settings.cover || 'full';
    styles.forEach(function (r) { r.checked = r.value === style; });
    // The contents list is on a cover page of its own; a band has no room for it.
    document.getElementById('cover-contents-label').hidden = style === 'compact';
  }
  syncCover();
  document.getElementById('design-name').addEventListener('input', function () { changed(false); });
  document.getElementById('design-description').addEventListener('input', function () { changed(false); });
  var tenantPick = document.getElementById('preview-tenant');
  if (tenantPick) tenantPick.addEventListener('change', function () {
    data.tenant = tenantId();
    ['open-pdf', 'open-page'].forEach(function (id) {
      var a = document.getElementById(id);
      if (a) a.href = a.dataset.pattern.replace('/tenants/0/', '/tenants/' + tenantId() + '/');
    });
    history.replaceState(null, '', location.pathname + '?tenant=' + tenantId());
    reloadPreview();
  });
  window.addEventListener('beforeunload', function (e) { if (dirty || saving) { e.preventDefault(); e.returnValue = ''; } });

  var gripSvg = '<svg viewBox="0 0 24 24" width="16" height="16" fill="currentColor" aria-hidden="true"><circle cx="9" cy="6" r="1.6"/><circle cx="15" cy="6" r="1.6"/><circle cx="9" cy="12" r="1.6"/><circle cx="15" cy="12" r="1.6"/><circle cx="9" cy="18" r="1.6"/><circle cx="15" cy="18" r="1.6"/></svg>';
  draw();
})();
