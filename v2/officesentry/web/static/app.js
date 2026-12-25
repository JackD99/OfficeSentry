/* Every portal page. No dependencies.
 * Wide tables: a box that scrolls sideways can be focused, so keyboard users can scroll it too (WCAG 2.1.1).
 * PDF links (any link to a .pdf): a PDF can take a few seconds to build, so the link shows
 *   "Preparing your PDF…" until the file arrives, then saves it. With several asked for, it shows until the last has
 *   arrived. When other long ones are ahead of it, it says so and asks again. A page instead of a PDF (no WeasyPrint:
 *   the print-ready page) or any error falls back to opening the link normally. */
(function () {
  if (!window.fetch || !window.URL || !URL.createObjectURL) return;
  var status = null, fades = null;
  var asked = [];  // the PDFs asked for on this page that haven't started downloading, each with what to say of it
  function say(text, done) {
    if (!status) {
      status = document.createElement('div');
      status.className = 'pdf-status';
      status.setAttribute('role', 'status');
      document.body.appendChild(status);
    }
    status.textContent = text;
    status.classList.toggle('done', !!done);
    status.hidden = !text;
    clearTimeout(fades);
    if (done) fades = setTimeout(function () { say(''); }, 4000);
  }
  function sayOf(pdf, text) {
    pdf.text = text;
    say(asked[asked.length - 1].text);
  }
  // One is done with: what's said is about the ones still on their way, and "ready" only once there are none.
  function finished(pdf, ready) {
    asked.splice(asked.indexOf(pdf), 1);
    if (asked.length) say(asked[asked.length - 1].text);
    else say(ready || '', !!ready);
  }
  function filename(response, href) {
    var m = /filename\*?=(?:UTF-8'')?"?([^";]+)"?/i.exec(response.headers.get('Content-Disposition') || '');
    return m ? decodeURIComponent(m[1]) : href.split('/').pop().split('?')[0];
  }
  // While other long PDFs are being made, the portal answers with a page that says so (X-PDF-Waiting): ask again.
  function later(href, waiting) {
    return new Promise(function (again) { setTimeout(again, 15000); }).then(function () { return ask(href, waiting); });
  }
  function ask(href, waiting) {
    return fetch(href, { credentials: 'same-origin' }).then(function (r) {
      if (r.status !== 503 || !r.headers.get('X-PDF-Waiting')) return r;
      waiting();
      return later(href, waiting);
    });
  }
  function save(r) {
    if (!r.ok || r.redirected || (r.headers.get('Content-Type') || '').indexOf('application/pdf') !== 0) throw new Error('open');
    var name = filename(r, new URL(r.url).pathname);
    return r.blob().then(function (blob) {
      var link = document.createElement('a');
      link.href = URL.createObjectURL(blob);
      link.download = name;
      document.body.appendChild(link);
      link.click();
      link.remove();
      setTimeout(function () { URL.revokeObjectURL(link.href); }, 60000);
      return name;
    });
  }
  document.addEventListener('click', function (e) {
    var a = e.target.closest && e.target.closest('a[href]');
    if (!a || e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    var url = new URL(a.href, window.location.href);
    if (url.origin !== window.location.origin || !/\.pdf$/i.test(url.pathname) || a.hasAttribute('download')) return;
    e.preventDefault();
    if (a.getAttribute('aria-busy') === 'true') return;
    a.setAttribute('aria-busy', 'true');
    a.classList.add('preparing');
    var pdf = {};
    asked.push(pdf);
    sayOf(pdf, 'Preparing your PDF…');
    ask(url.href, function () { sayOf(pdf, 'Waiting for other long PDFs…'); })
      .then(save)
      .then(function (name) { finished(pdf, 'Your PDF is ready: ' + name); })
      .catch(function () { finished(pdf); window.location.href = url.href; })
      .then(function () { a.removeAttribute('aria-busy'); a.classList.remove('preparing'); });
  });
  // The page that says so, opened at the PDF's own address (pdf_waiting.html): it asks again, then says it's ready.
  var page = document.querySelector('[data-pdf-waiting]');
  if (page) {
    later(window.location.href, function () {})
      .then(save)
      .then(function () {
        page.querySelector('[data-waiting]').hidden = true;
        page.querySelector('[data-ready]').hidden = false;
      })
      .catch(function () { window.location.reload(); });
  }
})();

/* Forms. A form or submit button with data-confirm="What happens?" asks first, in the portal's own dialog:
 * the first question is the heading and the rest the words under it (data-confirm-title names the heading
 * instead), the button says what the submit button says (or data-confirm-action), in red when that button
 * is .danger or the form or button has data-danger. The cursor starts on Cancel.
 * Then every form that posts shows its button busy (a spinner, or the form's data-busy words: "Sending…")
 * and ignores further presses until the next page arrives; the browser's Back button finds it as it was.
 * data-no-busy leaves a form out (one that downloads a file and stays on the page). */
(function () {
  var dialog = null, pending = null;
  function build() {
    dialog = document.createElement('dialog');
    dialog.className = 'confirm-dialog';
    dialog.setAttribute('aria-labelledby', 'confirm-title');
    dialog.setAttribute('aria-describedby', 'confirm-text');
    dialog.innerHTML = '<form method="dialog"><h2 id="confirm-title"></h2><p id="confirm-text"></p>' +
      '<div class="confirm-actions"><button value="cancel" class="confirm-cancel">Cancel</button><button value="ok" class="confirm-ok"></button></div></form>';
    dialog.addEventListener('close', function () {
      var go = dialog.returnValue === 'ok' && pending;
      var form = pending && pending.form, submitter = pending && pending.submitter;
      pending = null;
      if (go) send(form, submitter);
    });
    document.body.appendChild(dialog);
  }
  function send(form, submitter) {
    form.dataset.confirmed = '1';
    if (form.requestSubmit) form.requestSubmit(submitter || undefined);
    else if (submitter) submitter.click();
    else form.submit();
  }
  function submitButton(form) {
    return form.querySelector('button:not([type=button]), input[type=submit]');
  }
  function ask(form, submitter, holder) {
    if (!dialog) build();
    var words = holder.getAttribute('data-confirm');
    var title = holder.getAttribute('data-confirm-title') || form.getAttribute('data-confirm-title');
    var text = words;
    if (!title) {  // "Delete Gold? Its clients are kept." is a heading and a line under it
      var cut = words.indexOf('? ');
      title = cut === -1 ? words : words.slice(0, cut + 1);
      text = cut === -1 ? '' : words.slice(cut + 2);
    }
    var button = submitter || submitButton(form);
    var label = holder.getAttribute('data-confirm-action') || form.getAttribute('data-confirm-action') ||
      (button && (button.tagName === 'INPUT' ? button.value : button.textContent.trim())) || 'Continue';
    var danger = (button && button.classList.contains('danger')) || holder.hasAttribute('data-danger') || form.hasAttribute('data-danger');
    dialog.querySelector('h2').textContent = title;
    var p = dialog.querySelector('p');
    p.textContent = text;
    p.hidden = !text;
    var ok = dialog.querySelector('.confirm-ok');
    ok.textContent = label;
    ok.className = 'confirm-ok ' + (danger ? 'danger' : 'primary');
    pending = { form: form, submitter: submitter };
    dialog.returnValue = '';
    dialog.showModal();
    dialog.querySelector('.confirm-cancel').focus();
  }
  // In the capture phase, so the question comes before any page's own handling of the submit.
  document.addEventListener('submit', function (e) {
    var form = e.target, submitter = e.submitter || null;
    if (form.method === 'dialog') return;
    var holder = submitter && submitter.hasAttribute('data-confirm') ? submitter : form.hasAttribute('data-confirm') ? form : null;
    if (holder && form.dataset.confirmed !== '1') {
      e.preventDefault();
      e.stopImmediatePropagation();
      if (typeof HTMLDialogElement === 'function') ask(form, submitter, holder);
      else if (window.confirm(holder.getAttribute('data-confirm'))) send(form, submitter);
      return;
    }
    delete form.dataset.confirmed;
    if (form.dataset.sending === '1') { e.preventDefault(); e.stopImmediatePropagation(); return; }
    if (form.method !== 'post' || form.hasAttribute('data-no-busy') || form.target) return;
    // Once every handler has had its say: a page that sends the form itself (fetch) has cancelled it.
    setTimeout(function () {
      if (e.defaultPrevented) return;
      form.dataset.sending = '1';
      var b = submitter || submitButton(form);
      if (!b) return;
      b.setAttribute('aria-busy', 'true');
      b.setAttribute('aria-disabled', 'true');
      if (form.dataset.busy && b.tagName === 'BUTTON') { b.dataset.label = b.innerHTML; b.textContent = form.dataset.busy; }
    }, 0);
  }, true);
  // Back to a page the browser kept: its buttons work again.
  window.addEventListener('pageshow', function (e) {
    if (!e.persisted) return;
    document.querySelectorAll('form[data-sending]').forEach(function (f) { delete f.dataset.sending; });
    document.querySelectorAll('button[aria-busy="true"], input[aria-busy="true"]').forEach(function (b) {
      if (b.dataset.label !== undefined) { b.innerHTML = b.dataset.label; delete b.dataset.label; }
      b.removeAttribute('aria-busy');
      b.removeAttribute('aria-disabled');
    });
  });
})();

(function () {
  function focusable() {
    document.querySelectorAll('.scroll-x, .table-scroll, .chart-scroll').forEach(function (box) {
      if (box.scrollWidth > box.clientWidth + 1) {
        if (!box.hasAttribute('tabindex')) box.setAttribute('tabindex', '0');
        if (!box.hasAttribute('role')) box.setAttribute('role', 'region');
        if (!box.hasAttribute('aria-label')) {
          var card = box.closest('section, .card');
          var heading = card && card.querySelector('h1, h2, h3');
          box.setAttribute('aria-label', heading ? heading.textContent.trim() + ' (scrolls sideways)' : 'More to the side (scrolls sideways)');
        }
      }
    });
  }
  var timer;
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', focusable);
  else focusable();
  window.addEventListener('resize', function () { clearTimeout(timer); timer = setTimeout(focusable, 150); });
})();

/* Tenant pages, from 641px wide where the window is tall enough: the header's tab bar stays pinned to the top of the window as the page
 * scrolls, with the tenant's name in it (.tenant-head[data-pin], app.css). Pure CSS position: sticky with
 * a negative top, so nothing changes height and the page never jumps; this only measures. The Reports tab's
 * picker scrolls to the open report. window.officeSentryHead runs again after a view loads in place. */
(function () {
  var wide = window.matchMedia ? window.matchMedia('(min-width: 641px) and (min-height: 600px)') : { matches: true };
  var GAP = 10;  // px of the header kept above the tabs while pinned
  var head = null, top = 0;
  // The menu's bar across the top stays in view too, so the tabs pin just under it instead of over it. Compact on a
  // laptop has its menu down the side and no bar.
  function bar() {
    var el = document.querySelector('.topbar');
    return el ? el.offsetHeight : 0;
  }
  function measure() {
    var root = document.documentElement;
    if (!head || !wide.matches) {
      if (head) head.classList.remove('pinned', 'stuck');
      root.style.removeProperty('--pin-h');
      return;
    }
    head.classList.add('pinned');
    var tabs = head.querySelector('.tabs');
    var keep = bar() + tabs.offsetHeight + GAP;
    top = keep - head.offsetHeight;
    head.style.setProperty('--head-top', top + 'px');
    root.style.setProperty('--pin-h', keep + 'px');
    check();
  }
  function check() {
    if (head && head.classList.contains('pinned')) head.classList.toggle('stuck', head.getBoundingClientRect().top <= top + 0.5);
  }
  function picker() {
    var list = document.getElementById('report-list');
    var open = list && list.querySelector('a[aria-current]');
    if (!open) return;
    // Only when the open report is out of sight: the list's top, with the summaries, otherwise stays in view.
    var box = list.getBoundingClientRect(), item = open.getBoundingClientRect();
    if (item.bottom > box.bottom) list.scrollTop += Math.round(item.top - box.top - list.clientHeight / 3);
  }
  function start() {
    head = document.querySelector('.tenant-head[data-pin]');
    measure();
    picker();
    // Web fonts change line heights, so measure again once they're in: the open report's place in the
    // picker (and the pinned bar's height) then come out the same on every load.
    if (document.fonts && document.fonts.ready) document.fonts.ready.then(function () { measure(); picker(); });
  }
  window.officeSentryHead = start;
  // The All reports menu is closed as the page loads, so its list is measured as it opens: it reaches down
  // to the foot of the window (and scrolls inside), however far down the page the menu opens.
  document.addEventListener('toggle', function (e) {
    if (e.target.id !== 'report-switch' || !e.target.open) return;
    var list = document.getElementById('report-list');
    if (list) list.style.maxHeight = Math.max(240, Math.floor(window.innerHeight - list.getBoundingClientRect().top - 16)) + 'px';
    picker();
  }, true);
  var ticking = false;
  window.addEventListener('scroll', function () {
    if (ticking) return;
    ticking = true;
    window.requestAnimationFrame(function () { ticking = false; check(); });
  }, { passive: true });
  var timer;
  window.addEventListener('resize', function () { clearTimeout(timer); timer = setTimeout(measure, 100); });
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start);
  else start();
})();

/* Copy buttons: data-copy="#id" copies that element's text (a textarea's value) to the clipboard and says so;
 * data-copy-text="..." copies the attribute's own text (a link); data-copy-rows="table-id" copies the rows shown
 * in that table, as a table and as tab-separated text (window.officeSentryRows, tables.js). */
(function () {
  function fallback(text) {
    var box = document.createElement('textarea');
    box.value = text;
    box.setAttribute('readonly', '');
    box.style.position = 'fixed';
    box.style.opacity = '0';
    document.body.appendChild(box);
    box.select();
    var ok = false;
    try { ok = document.execCommand('copy'); } catch (e) { ok = false; }
    box.remove();
    return ok ? Promise.resolve() : Promise.reject(new Error('copy'));
  }
  // Each button's own label (its icon and words) as nodes, put back as they were after "Copied", so nothing
  // read from the page is ever parsed as HTML.
  var labels = new WeakMap();
  document.addEventListener('click', function (e) {
    var button = e.target.closest && e.target.closest('[data-copy], [data-copy-text], [data-copy-rows]');
    if (!button) return;
    var text = button.getAttribute('data-copy-text'), html = null, said = button.getAttribute('data-copied') || 'Copied';
    if (button.hasAttribute('data-copy-rows')) {
      var rows = window.officeSentryRows && window.officeSentryRows(button.getAttribute('data-copy-rows'));
      if (!rows) return;
      text = rows.text;
      html = rows.html;
      said = rows.total > rows.rows
        ? 'Copied ' + rows.rows.toLocaleString('en-GB') + ' of ' + rows.total.toLocaleString('en-GB') + ' rows'
        : 'Copied ' + rows.rows + (rows.rows === 1 ? ' row' : ' rows');
      said += ', ' + rows.columns + (rows.columns === 1 ? ' column' : ' columns');
    } else if (text === null) {
      var source = document.querySelector(button.getAttribute('data-copy'));
      if (!source) return;
      text = source.value !== undefined ? source.value : source.textContent;
    }
    var clip = navigator.clipboard && window.isSecureContext ? navigator.clipboard : null;
    var done = !clip ? fallback(text)
      : html && clip.write && window.ClipboardItem
        ? clip.write([new ClipboardItem({
          'text/plain': new Blob([text], { type: 'text/plain' }),
          'text/html': new Blob([html], { type: 'text/html' })
        })])
        : clip.writeText(text);
    if (!labels.has(button)) labels.set(button, Array.prototype.slice.call(button.childNodes));
    var label = labels.get(button);
    done.then(function () {
      button.classList.add('copied');
      button.textContent = said;
    }, function () {
      button.textContent = 'Select and copy';
    }).then(function () {
      setTimeout(function () { button.replaceChildren.apply(button, label); button.classList.remove('copied'); }, 2000);
    });
  });
})();

/* Report previews ([data-paper]: a box holding the iframe of a report page, in the report designer and the
 * month-end review). The page is drawn as wide as the printed page's text, so it lays out as the PDF does (four
 * figures to a row, half-width blocks side by side) rather than as a phone would, then shrunk to fit the box.
 * The box's height stays put; the page scrolls inside it. */
(function () {
  var PAGE = 760;
  var boxes = document.querySelectorAll('[data-paper]');
  if (!boxes.length) return;
  function fit(box) {
    var frame = box.querySelector('iframe');
    if (!frame || !box.clientWidth) return;
    var scale = Math.min(1, box.clientWidth / PAGE);
    frame.style.width = PAGE + 'px';
    frame.style.height = Math.ceil(box.clientHeight / scale) + 'px';
    frame.style.transform = 'scale(' + scale + ')';
    box.classList.toggle('shrunk', scale < 1);
  }
  boxes.forEach(function (box) {
    box.classList.add('fitted');
    fit(box);
    if (window.ResizeObserver) new ResizeObserver(function () { fit(box); }).observe(box);
    else window.addEventListener('resize', function () { fit(box); });
  });
})();

/* The parts of a mailbox's, group's or site's page (<details class="part">): open on laptops, folded to their heading and
 * summary on phones. A person's and a device's (.folds) are folded everywhere, open one by one or all at once, and print
 * open. A link to anything folded (#password), or to something inside it, opens it. */
(function () {
  var folds = document.querySelector('.folds');
  if (!folds && !document.querySelector('details[id]')) return;
  function reveal(hash) {
    var target = null;
    try { target = hash && hash.length > 1 && document.getElementById(decodeURIComponent(hash.slice(1))); } catch (e) { return; }
    if (!target) return;
    var closed = target.closest('details:not([open]):not(.menu)');
    for (var d = target.closest('details'); d; d = d.parentElement.closest('details')) {
      if (!d.classList.contains('menu')) d.open = true;
    }
    if (closed && folds && folds.contains(target)) target.scrollIntoView();
  }
  if (window.matchMedia && window.matchMedia('(max-width: 640px)').matches) {
    document.querySelectorAll('details.part[id]').forEach(function (d) {
      if ('#' + d.id !== window.location.hash) d.open = false;
    });
  }
  document.addEventListener('click', function (e) {
    var a = e.target.closest && e.target.closest('a[href^="#"]');
    if (a) reveal(a.getAttribute('href'));
  });
  window.addEventListener('hashchange', function () { reveal(window.location.hash); });
  reveal(window.location.hash);
  if (!folds) return;

  var all = folds.querySelector('[data-open-all]');
  var parts = Array.prototype.slice.call(folds.querySelectorAll('details.part'));
  function label() {
    var open = parts.every(function (d) { return d.open; });
    all.textContent = open ? 'Fold all' : 'Open all';
    all.setAttribute('aria-expanded', String(open));
  }
  all.hidden = false;
  all.addEventListener('click', function () {
    var open = !parts.every(function (d) { return d.open; });
    parts.forEach(function (d) { d.open = open; });
  });
  parts.forEach(function (d) { d.addEventListener('toggle', label); });
  label();

  // Paper can't be opened: everything folded on the page prints open, and folds again after.
  var opened = [];
  window.addEventListener('beforeprint', function () {
    document.querySelectorAll('main details:not([open]):not(.menu)').forEach(function (d) { d.open = true; opened.push(d); });
  });
  window.addEventListener('afterprint', function () {
    opened.forEach(function (d) { d.open = false; });
    opened = [];
  });
})();

/* The setup wizards (App connection, Staff sign-in). Copy the sign-in code; fill a field from a button
 * ([data-fill]); and while Office Sentry waits for the Microsoft sign-in ([data-setup-wait]), check with it
 * every few seconds (it asks Microsoft) and move on by itself once the app is created or something went wrong. */
(function () {
  document.querySelectorAll('[data-copy]').forEach(function (button) {
    button.addEventListener('click', function () {
      var text = document.querySelector(button.dataset.copy).textContent.trim();
      if (navigator.clipboard) {
        navigator.clipboard.writeText(text).then(function () { button.textContent = 'Copied'; });
      }
    });
  });
  document.querySelectorAll('[data-fill]').forEach(function (button) {
    button.addEventListener('click', function () {
      var input = document.querySelector(button.dataset.fill);
      input.value = button.dataset.value;
      input.focus();
    });
  });
  // Something the worker is doing for this page (a backup): ask until it's done, then show the result.
  var doing = document.querySelector('[data-until-done]');
  if (doing && window.fetch) {
    (function ask() {
      setTimeout(function () {
        fetch(doing.dataset.untilDone, {credentials: 'same-origin', headers: {'Accept': 'application/json'}})
          .then(function (r) { return r.ok ? r.json() : {}; })
          .then(function (d) { if (d.done) { location.reload(); } else { ask(); } })
          .catch(ask);
      }, 3000);
    })();
  }
  var box = document.querySelector('[data-setup-wait]');
  if (!box || !window.fetch) { return; }
  var token = document.querySelector('input[name=csrf_token]');
  var text = box.querySelector('[data-setup-text]'), left = box.querySelector('[data-setup-left]');
  function minutes(seconds) {
    var m = Math.ceil(seconds / 60);
    return m <= 1 ? 'less than a minute' : m + ' more minutes';
  }
  function check() {
    fetch(box.dataset.check, {method: 'POST', credentials: 'same-origin',
                              headers: {'Accept': 'application/json', 'X-CSRFToken': token ? token.value : ''}})
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (d) {
        if (!d) { setTimeout(check, 10000); return; }
        if (d.status !== 'waiting' && d.status !== 'working') { location.reload(); return; }
        text.textContent = d.status === 'working' ? (box.dataset.working || 'Signed in. Creating the app…')
          : (d.note || 'Waiting for you to sign in. This page moves on by itself.');
        if (left) { left.textContent = minutes(d.seconds_left); }
        setTimeout(check, Math.max(d.wait || 5, 2) * 1000);
      })
      .catch(function () { setTimeout(check, 10000); });
  }
  setTimeout(check, Math.max(parseInt(box.dataset.setupWait, 10) || 5, 2) * 1000);
})();

/* Switch client (_macros.tenant_header): the clients this person opened last come first, under Recent. Kept in this
 * browser for this account, as the jump box keeps its recent places; every client still lists below. */
(function () {
  var menu = document.querySelector('[data-recent]');
  if (!menu) return;
  var store = 'recent-clients:' + menu.getAttribute('data-recent');
  var here = menu.getAttribute('data-here');
  var KEEP = 5;
  var seen;
  try { seen = JSON.parse(localStorage.getItem(store) || '[]'); } catch (e) { seen = []; }
  if (!Array.isArray(seen)) seen = [];
  var group = menu.querySelector('[data-recent-group]');
  var list = group && group.querySelector('ul');
  if (list) {
    seen.forEach(function (id) {
      var item = id !== here && menu.querySelector('li[data-tenant="' + String(id).replace(/[^0-9]/g, '') + '"]');
      if (item && list.children.length < KEEP) list.appendChild(item);
    });
    // The client being looked at heads the group, so the menu opens at the top rather than scrolled to it.
    var current = list.children.length && menu.querySelector('li[data-tenant="' + here + '"]');
    if (current) list.insertBefore(current, list.firstChild);
    group.hidden = !list.children.length;
    var rest = menu.querySelector('[data-recent-label]');
    if (rest) rest.hidden = group.hidden;
  }
  seen = [here].concat(seen.filter(function (id) { return id !== here; })).slice(0, KEEP + 1);
  try { localStorage.setItem(store, JSON.stringify(seen)); } catch (e) { /* not kept */ }
})();

/* Charts (reports/charts.py): a day of a line or a day's bar carries data-day. In a card with a form[data-day-go] it
 * sends that form with the day as "on", from the form's data-day-min (Activity history: Sign-in activity for the week
 * to that day); on a report with "Show as it was on" it sends that form, showing the report as it was that day. Days
 * outside those dates stay as they are.
 * A line's days can sit closer together than a pointer can choose, so a row under it names the day picked and its
 * value, steps to the day before or after, and opens it. A mouse opens the day the row names as it moves; a tap where
 * the days are narrower than a finger only picks one. The date picker is the other way to the same place.
 * Forms are looked up as they're needed: tables.js replaces the page's content in place, and calls
 * officeSentryCharts again for the new charts. */
(function () {
  var FINGER = 24;  // px: a tap on a narrower day picks it rather than opening it
  var NS = 'http://www.w3.org/2000/svg';
  var kept = { view: '' };  // the view chosen (History or With forecast), over an in-place change of the page
  function form(hit) {
    var card = hit.closest('.card');
    return card && card.querySelector('form[data-day-go]');
  }
  function target(hit) {
    var day = hit.getAttribute('data-day');
    var go = form(hit);
    var input = go ? go.elements.namedItem('on') : document.querySelector('form.date-pick input[type=date][name=on]');
    if (!input) return null;
    var min = go ? go.getAttribute('data-day-min') : input.min;
    var max = go ? '' : input.max;
    if ((min && day < min) || (max && day > max)) return null;
    return function () {
      input.value = day;
      if (input.form.requestSubmit) input.form.requestSubmit(); else input.form.submit();
    };
  }
  function shape(svg, name, set) {
    var el = document.createElementNS(NS, name);
    Object.keys(set).forEach(function (k) { el.setAttribute(k, set[k]); });
    svg.appendChild(el);
    return el;
  }
  function button(text, label, act) {
    var b = document.createElement('button');
    b.type = 'button';
    b.className = 'sm';
    b.textContent = text;
    if (label) b.setAttribute('aria-label', label);
    b.addEventListener('click', act);
    return b;
  }
  /* The row under a line, for every view of it (charts.chart_views): one day is picked in all of them. */
  function picker(box, svgs) {
    var days = Array.prototype.slice.call(svgs[0].querySelectorAll('.go'));
    var shown = document.querySelector('form.date-pick input[type=date][name=on]');
    var at = days.length - 1;
    if (shown) days.forEach(function (d, i) { if (d.getAttribute('data-day') <= shown.defaultValue) at = i; });
    var row = document.createElement('div');
    row.className = 'chart-day';
    var said = document.createElement('output');
    said.setAttribute('aria-live', 'polite');
    var before = button('‹', 'Day before', function () { pick(at - 1); });
    var after = button('›', 'Day after', function () { pick(at + 1); });
    var open = button('Show this day', '', function () { var go = target(days[at]); if (go) go(); });
    [before, said, after, open].forEach(function (el) { row.appendChild(el); });
    // The arrow keys step along the line from any of these buttons.
    row.addEventListener('keydown', function (e) {
      var to = { ArrowLeft: at - 1, ArrowRight: at + 1, Home: 0, End: days.length - 1 }[e.key];
      if (to === undefined || e.altKey || e.ctrlKey || e.metaKey || e.shiftKey) return;
      e.preventDefault();
      pick(to);
    });
    var marks = svgs.map(function (svg) {
      return { line: shape(svg, 'line', { 'class': 'picked-line' }), dot: shape(svg, 'circle', { 'class': 'picked', r: 4 }) };
    });
    function pick(i) {
      if (i < 0 || i >= days.length) return;
      at = i;
      var day = days[i].getAttribute('data-day');
      said.textContent = days[i].querySelector('title').textContent;
      // The buttons stay focusable at either end, so stepping there doesn't lose the keyboard's place.
      before.setAttribute('aria-disabled', i === 0 ? 'true' : 'false');
      after.setAttribute('aria-disabled', i === days.length - 1 ? 'true' : 'false');
      open.disabled = !!shown && shown.defaultValue === day;
      svgs.forEach(function (svg, n) {
        var hit = svg.querySelector('[data-day="' + day + '"]');
        var xy = hit.getAttribute('data-at').split(',');
        var top = Number(hit.getAttribute('y')), line = marks[n].line, dot = marks[n].dot;
        line.setAttribute('x1', xy[0]); line.setAttribute('x2', xy[0]);
        line.setAttribute('y1', top); line.setAttribute('y2', top + Number(hit.getAttribute('height')));
        dot.setAttribute('cx', xy[0]); dot.setAttribute('cy', xy[1]);
      });
    }
    function indexOf(hit) {
      var day = hit.getAttribute('data-day');
      return days.findIndex(function (d) { return d.getAttribute('data-day') === day; });
    }
    svgs.forEach(function (svg) {
      svg.addEventListener('pointermove', function (e) {
        var hit = e.pointerType === 'mouse' && e.target.closest('.go');
        if (hit) pick(indexOf(hit));
      });
      svg.officeSentryPick = function (hit) { pick(indexOf(hit)); };
    });
    box.parentNode.insertBefore(row, box.nextSibling);
    pick(at);
  }
  function setup(root) {
    root.querySelectorAll('svg.chart').forEach(function (svg) {
      if (svg.hasAttribute('data-ready')) return;
      svg.setAttribute('data-ready', '');
      svg.querySelectorAll('[data-day]').forEach(function (hit) {
        if (!target(hit)) return;
        hit.classList.add('go');
        if (svg.classList.contains('line')) return;  // the row under it says what a click does
        var tip = hit.querySelector('title');
        var go = form(hit);
        var hint = go ? go.getAttribute('data-day-hint') : 'Select to show the report as it was that day.';
        if (tip) tip.textContent += '. ' + hint;
      });
    });
    root.querySelectorAll('.chart-views').forEach(function (views) {
      var again = kept.view && views.querySelector('input[value="' + kept.view + '"]');
      if (again) again.checked = true;
    });
    var done = [];
    root.querySelectorAll('svg.chart.line').forEach(function (svg) {
      var box = svg.closest('.chart-views') || svg;
      if (done.indexOf(box) !== -1 || !svg.querySelector('.go') || box.hasAttribute('data-picker')) return;
      done.push(box);
      box.setAttribute('data-picker', '');
      picker(box, box === svg ? [svg] : Array.prototype.slice.call(box.querySelectorAll('svg.chart.line')));
    });
  }
  setup(document);
  window.officeSentryCharts = setup;
  document.addEventListener('change', function (e) {
    if (e.target.closest && e.target.closest('.chart-views')) kept.view = e.target.value;
  });
  var touch = false;  // a click doesn't say what made it in every browser
  document.addEventListener('pointerdown', function (e) { touch = e.pointerType === 'touch'; }, true);
  document.addEventListener('click', function (e) {
    var hit = e.target.closest && e.target.closest('svg.chart .go[data-day]');
    if (!hit || e.button !== 0) return;
    var svg = hit.ownerSVGElement;
    if (touch && svg.officeSentryPick && hit.getBoundingClientRect().width < FINGER) { svg.officeSentryPick(hit); return; }
    var go = target(hit);
    if (go) go();
  });
})();
