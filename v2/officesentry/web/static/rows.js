/* What selecting a row opens (reports/rows.py). No dependencies; every page loads this file after tables.js.
 * A row that opens something carries .opens and one link that says where (a.row-open; on Findings, a.sheet-link).
 * The rest of the row opens the same place, except its own links, buttons, lists and notes to read or copy.
 *   - A row of a hand-written table counts too when its first cell, or its only link, goes to a page: mark() finds
 *     them. A row with a form in it, or that opens nothing, is left alone, so it never lights up for no reason.
 *   - a.row-open[data-row] is the row's details (?row= on this page). They open in a panel (a dialog) over the page
 *     without loading it again: beside it on a laptop, over all of it on a phone. The address goes with it, so
 *     Back closes it, and a link to it opens the page with the panel. tables.js leaves the page alone when only
 *     the row in the address changed. Without this script the link loads the page with the details at its top. */
(function () {
  if (window.officeSentryRowLinks) return;
  var OWN = 'a, button, input, select, textarea, summary, label, form, details, [role=button]';
  var main = document.querySelector('main');
  if (!main) return;

  /* The link a row opens, or null. */
  function linkOf(row) {
    return row.querySelector('a.row-open') || row.querySelector('a.sheet-link') || row.querySelector('a[data-opens]');
  }
  function goes(a) {  // a page of the portal, not a download, a view of this table or something done to the row
    return a.getAttribute('href').charAt(0) !== '#' && !a.target && !a.hasAttribute('download') && !a.hasAttribute('data-view')
      && !a.classList.contains('btn') && a.origin === window.location.origin && !/\.(pdf|xlsx|csv|docx|txt|zip|cer|json)$/.test(a.pathname);
  }
  function mark() {
    main.querySelectorAll('table > tbody > tr:not(.opens)').forEach(function (row) {
      if (row.matches('.group-head, .group, .row-note, .inspect-slot, [data-inspect]')) return;
      if (row.querySelector('a.sheet-link')) { row.classList.add('opens'); return; }
      if (row.querySelector('input:not([type=hidden]), select, textarea')) return;
      var links = Array.prototype.filter.call(row.querySelectorAll('a[href]'), goes);
      var first = links.filter(function (a) { return a.closest('td, th') === row.cells[0]; });
      var places = links.map(function (a) { return a.href; }).filter(function (href, i, all) { return all.indexOf(href) === i; });
      var link = first[0] || (places.length === 1 ? links[0] : null);
      if (!link) return;
      link.setAttribute('data-opens', '');
      row.classList.add('opens');
    });
  }
  window.officeSentryRowLinks = mark;
  mark();

  function rowAt(target) {  // the row a click is for: a note line belongs to the row above it
    var row = target.closest && target.closest('main tr'), own = row && target.closest(OWN);
    if (!row || (own && row.contains(own))) return null;
    while (row && row.classList.contains('row-note')) row = row.previousElementSibling;
    return row && row.classList.contains('opens') ? row : null;
  }
  function selecting() {  // someone marking text in a row to copy it isn't opening it
    var s = window.getSelection && window.getSelection();
    return !!s && !s.isCollapsed && !!s.toString().trim();
  }
  document.addEventListener('click', function (e) {
    if (e.defaultPrevented || e.button !== 0) return;
    var plain = !(e.metaKey || e.ctrlKey || e.shiftKey || e.altKey);
    var own = e.target.closest && e.target.closest('a[data-row]');
    if (own && plain && inPlace) { e.preventDefault(); show(own.href, own, true); return; }
    var row = rowAt(e.target), link = row && linkOf(row);
    if (!link || selecting()) return;
    if (plain) link.click();
    else if (e.metaKey || e.ctrlKey) window.open(link.href, '_blank', 'noopener');
  });
  document.addEventListener('auxclick', function (e) {  // the middle button opens a row in a new tab, as it does a link
    var row = e.button === 1 && !e.defaultPrevented && rowAt(e.target), link = row && linkOf(row);
    if (link) window.open(link.href, '_blank', 'noopener');
  });

  /* The panel. */
  var box = document.createElement('dialog');
  var inPlace = typeof box.showModal === 'function' && !!window.fetch && !!window.DOMParser && !!history.pushState;
  if (!inPlace) return;
  box.className = 'row-dialog';
  box.setAttribute('aria-labelledby', 'row-title');
  document.body.appendChild(box);
  var from = null, wanted = 0;

  /* The rows before and after the one that's open, in its table as it's drawn: a search or a filter leaves some out.
   * Selecting a line inside the panel opens another table's row, and these still go by the row it was opened from. */
  function beside(step) {
    var table = from && from.isConnected && from.closest('table');
    if (!table) return null;
    var rows = Array.prototype.filter.call(table.querySelectorAll('a.row-open[data-row]'), function (a) {
      return a.getClientRects().length > 0;
    });
    var at = rows.indexOf(from);
    return at === -1 ? null : rows[at + step] || null;
  }
  function step(by, focus) {
    var link = beside(by);
    if (!link) return;
    link.scrollIntoView({ block: 'nearest' });
    show(link.href, link, 'replace', focus);
  }
  function arrows(sheet) {  // drawn here: without this script there's no panel to step through
    var close = sheet.querySelector('.sheet-close'), shape = close && close.querySelector('.icon');
    if (!close || !(beside(-1) || beside(1))) return;
    var box = document.createElement('span');
    box.className = 'sheet-steps';
    [[-1, 'Previous row', 'k'], [1, 'Next row', 'j']].forEach(function (s) {
      var b = document.createElement('button');
      b.type = 'button';
      b.className = 'btn sm ghost';
      b.title = s[1] + ' (' + s[2] + ')';
      b.setAttribute('aria-label', s[1]);
      b.setAttribute('data-step', s[0]);
      b.disabled = !beside(s[0]);
      var icon = shape.cloneNode(false);
      icon.innerHTML = '<path d="m9 6 6 6-6 6"/>';
      b.appendChild(icon);
      box.appendChild(b);
    });
    close.parentNode.insertBefore(box, close);
  }

  function without(href) {  // this page with no row open
    var url = new URL(href, window.location.href);
    url.searchParams.delete('row');
    return url.href;
  }
  function asks(href) { return new URL(href, window.location.href).searchParams.get('row'); }
  function put(sheet, focus) {
    box.textContent = '';
    box.appendChild(sheet);
    arrows(sheet);
    if (!box.open) box.showModal();
    box.scrollTop = 0;
    var title = focus && box.querySelector('[data-step="' + focus + '"]:not([disabled])') || box.querySelector('#row-title');
    if (title) title.focus({ preventScroll: true });
  }
  /* Open the details at href. push: a new place in the history, so Back closes them; 'replace': the next row in the
   * same place, so Back still closes them. */
  function show(href, link, push, focus) {
    var mine = ++wanted;
    var row = link && link.closest('tr');
    if (row) row.classList.add('opening');
    function done() { if (row) row.classList.remove('opening'); }
    fetch(href, { credentials: 'same-origin', headers: { 'X-Requested-With': 'row' } })
      .then(function (r) {
        if (!r.ok || r.redirected) throw new Error('reload');
        return r.text();
      })
      .then(function (html) {
        done();
        if (mine !== wanted) return;
        var sheet = new DOMParser().parseFromString(html, 'text/html').getElementById('row-sheet');
        if (!sheet) throw new Error('reload');
        if (link && !box.contains(link)) from = link;
        if (push === 'replace') history.replaceState(history.state, '', href);
        else if (push) history.pushState({ view: true, row: true }, '', href);
        put(document.importNode(sheet, true), focus);
      })
      .catch(function () { done(); if (mine === wanted) window.location.href = href; });  // signed out, or a page that says why
  }
  function hide() {  // the panel only: the address is already right
    wanted++;
    if (box.open) box.close();
    box.textContent = '';
    var link = from;
    from = null;
    // After the browser has gone back: to an address with a #place it takes the focus away as it arrives.
    if (link) window.setTimeout(function () { if (link.isConnected && !box.open) link.focus({ preventScroll: true }); }, 0);
  }
  function close() {
    if (history.state && history.state.row) { history.back(); return; }  // popstate hides it
    history.replaceState(Object.assign({}, history.state, { row: false }), '', without(window.location.href));
    hide();
  }
  box.addEventListener('cancel', function (e) { e.preventDefault(); close(); });  // Escape
  box.addEventListener('keydown', function (e) {
    if (e.ctrlKey || e.metaKey || e.altKey || /^(INPUT|TEXTAREA|SELECT)$/.test(e.target.tagName)) return;
    if (e.key === 'j' || e.key === 'k') { e.preventDefault(); step(e.key === 'j' ? 1 : -1); }
  });
  box.addEventListener('click', function (e) {
    var by = e.target.closest('[data-step]');
    if (by) { step(Number(by.getAttribute('data-step')), by.getAttribute('data-step')); return; }
    if (e.target === box || e.target.closest('[data-row-close]')) { e.preventDefault(); close(); }
  });
  window.addEventListener('popstate', function () {
    if (asks(window.location.href)) show(window.location.href, null, false);
    else if (box.open) hide();
  });
  // The page was opened with a row in its address: its details are at the top of it.
  var drawn = document.getElementById('row-sheet');
  if (drawn) {
    from = Array.prototype.filter.call(main.querySelectorAll('a.row-open[data-row]'), function (a) {
      return asks(a.href) === asks(window.location.href);
    })[0] || null;
    put(drawn);
  }
})();
