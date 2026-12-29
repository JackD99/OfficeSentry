/* Changes that save as they're chosen (web/saving.py), with Undo.
 *   <form data-save>          a list: choosing saves it, then the page is drawn again, so its counts and order are right
 *   <form data-save="stay">   the same, on a page where somebody may be typing: it isn't drawn again
 *   <form data-save="ticks">  the rows ticked for this form, saved together by its button
 * Undo sends the form again with what was chosen before: a list's old value, or "value:data-was" of each ticked row.
 * Each form's Save button is in <noscript>, so nothing here is needed to make a change. */
(function () {
  'use strict';
  var KEY = 'officesentry-saved', AFTER_KEYS = 900;  // ms: arrow keys go through a closed list's options one by one
  var box = null, waiting = null, byKeys = false;
  if (!window.fetch || !window.URLSearchParams || !window.FormData) { return; }

  function close() { if (box) { box.remove(); box = null; } }
  function notice(text, bad, undo) {
    close();
    box = document.createElement('div');
    box.className = 'saved-notice' + (bad ? ' bad' : '');
    var said = document.createElement('span');
    said.setAttribute('role', bad ? 'alert' : 'status');
    box.appendChild(said);
    if (undo) {
      var b = document.createElement('button');
      b.type = 'button'; b.className = 'btn sm'; b.textContent = 'Undo';
      b.addEventListener('click', function () { b.disabled = true; send(undo.to, undo.body, null, undo.stay, undo.again); });
      box.appendChild(b);
    }
    var x = document.createElement('button');
    x.type = 'button'; x.className = 'btn sm ghost'; x.textContent = 'Close';
    x.addEventListener('click', close);
    box.appendChild(x);
    document.body.appendChild(box);
    said.textContent = text;
  }
  function keep(what) { try { sessionStorage.setItem(KEY, JSON.stringify(what)); return true; } catch (e) { return false; } }

  /* Send a change. undo: how to take it back. rows: how much of a long list was open, which the address may not say. */
  function send(to, body, undo, stay, again, failed, rows) {
    return fetch(to, { method: 'POST', credentials: 'same-origin', headers: { Accept: 'application/json' }, body: new URLSearchParams(body) })
      .then(function (r) {
        if (r.redirected || (r.headers.get('Content-Type') || '').indexOf('json') === -1) { throw new Error('page'); }
        return r.json();
      })
      .then(function (d) {
        if (d.ok === false) { notice(d.error, true); if (failed) { failed(); } return; }
        var said = undo ? d.said : 'Undone. ' + (again || d.said);
        if (!stay && keep({ said: said, undo: undo, at: Date.now(), path: location.pathname, y: window.scrollY })) {
          var url = new URL(location.href);
          (rows || []).forEach(function (v) { if (url.searchParams.getAll('rows').indexOf(v) === -1) { url.searchParams.append('rows', v); } });
          if (url.href === location.href) { location.reload(); } else { location.replace(url.href); }
          return;
        }
        if (stay && !undo) { document.dispatchEvent(new CustomEvent('undone', { detail: body })); }
        notice(said, false, undo);
      })
      .catch(function () {
        notice('That wasn’t saved. Check your connection, then load this page again and retry.', true);
        if (failed) { failed(); }
      });
  }
  function fields(form) { return Array.from(new FormData(form).entries()).map(function (e) { return [e[0], String(e[1])]; }); }

  function before(list) {
    if (list.dataset.was !== undefined) { return list.dataset.was; }
    var first = Array.prototype.find.call(list.options, function (o) { return o.defaultSelected; }) || list.options[0];
    return first ? first.value : '';
  }
  function save(list) {
    var form = list.form, was = before(list), now = list.value;
    if (!form || was === now) { return; }
    var body = fields(form), stay = form.dataset.save === 'stay';
    var undo = { to: form.action, stay: stay, again: form.dataset.again || '', body: body.map(function (f) { return f[0] === list.name ? [f[0], was] : f; }) };
    list.dataset.was = now;
    var menu = form.closest('details.menu');
    if (menu) { menu.open = false; }
    send(form.action, body, undo, stay, '', function () { list.dataset.was = was; list.value = was; },
      body.filter(function (f) { return f[0] === 'rows'; }).map(function (f) { return f[1]; }));
  }
  document.addEventListener('keydown', function (e) { byKeys = e.key !== 'Enter' && e.key !== ' '; }, true);
  document.addEventListener('pointerdown', function () { byKeys = false; }, true);
  document.addEventListener('change', function (e) {
    var list = e.target;
    if (list.matches && list.matches('form[data-save] select') && list.form.dataset.save !== 'ticks') {
      window.clearTimeout(waiting);
      waiting = window.setTimeout(function () { save(list); }, byKeys ? AFTER_KEYS : 0);
    }
    if (list.form && list.form.dataset.save === 'ticks') { ticked(list.form); }
  });

  /* Rows ticked for a form: it shows once there are some, and says how many. */
  function ticks(form) { return Array.prototype.filter.call(form.elements, function (el) { return el.type === 'checkbox' && el.checked && !(el.closest('tr') || {}).hidden; }); }
  function ticked(form) {
    var n = ticks(form).length, count = form.querySelector('[data-ticked]');
    form.hidden = !n;
    if (count) { count.textContent = n; }
  }
  function all() { document.querySelectorAll('form[data-save=ticks]').forEach(ticked); }
  document.addEventListener('submit', function (e) {
    var form = e.target;
    if (!form.dataset || form.dataset.save !== 'ticks') { return; }
    e.preventDefault();
    var rows = ticks(form), names = rows.map(function (r) { return r.name; });
    var kept = fields(form).filter(function (f) { return names.indexOf(f[0]) === -1; });
    send(form.action, kept.concat(rows.map(function (r) { return [r.name, r.value]; })),
      { to: form.action, stay: false, again: '', body: kept.concat(rows.map(function (r) { return [r.name, r.value + ':' + r.dataset.was]; })) },
      false, '', null, kept.filter(function (f) { return f[0] === 'rows'; }).map(function (f) { return f[1]; }));
  });
  document.addEventListener('undone', function (e) {  // on a page that isn't drawn again, the list goes back too
    e.detail.forEach(function (f) {
      document.querySelectorAll('form[data-save=stay] select').forEach(function (list) { if (list.name === f[0]) { list.value = f[1]; list.dataset.was = f[1]; } });
    });
  });
  document.addEventListener('input', all);
  window.addEventListener('pageshow', all);  // a browser can put the ticks back by itself

  var left = null;
  try { left = JSON.parse(sessionStorage.getItem(KEY)); sessionStorage.removeItem(KEY); } catch (e) { left = null; }
  if (left && left.path === location.pathname && Date.now() - left.at < 60000) {
    window.scrollTo(0, left.y);
    notice(left.said, false, left.undo);
  }
  all();
})();
