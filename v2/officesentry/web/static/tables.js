/* Tables, report search and in-place views. No dependencies.
 * Sorting: <table class="sortable"> with <button class="sort"> in each <th>; cells may carry data-sort.
 * Searching rows: data-filter lists the table ids that share one search, separated by spaces.
 * Report pickers: <form data-autosubmit> submits when its <select> changes.
 * Report search: <input data-report-search="list-id"> filters the list's [data-name] items, hiding empty
 *   .report-group blocks; a group marked data-search-only shows only while searching. The best match leads:
 *   data-name is "title | words people type | description", and a match in the title counts for most.
 * Row groups: <button data-group> in a <tbody class="group"> heading folds that group's rows;
 *   <button data-groups="table-id"> folds or opens every group in the table.
 * Views: <a data-view> links (filters, columns, sort on detail reports) load the next page in place,
 *   keeping the scroll position, open menus and anything typed in a row search. Plain links without JS. */
(function () {
  /* Every page loads this file (base.html); a page that also loads it gets one copy.
   * Long tables: a stacked table (table.stack-sm) shows its first rows, with "Show all" under it (capRows). */
  if (window.officeSentryTables) return;
  window.officeSentryTables = true;
  var CAP = 20, FEW = 5;
  var phone = window.matchMedia ? window.matchMedia('(max-width: 640px)') : { matches: false };
  function value(cell) {
    if (!cell) return null;
    var raw = cell.hasAttribute('data-sort') ? cell.getAttribute('data-sort') : cell.textContent.trim();
    if (raw === '' || raw === '–') return null;
    var n = Number(raw);
    return isNaN(n) ? raw.toLowerCase() : n;
  }
  function cellAt(row, index) {
    // Rows whose data cells are merged (no data for the report) sort last.
    var cells = row.cells;
    if (cells.length !== row.parentNode.parentNode.tHead.rows[0].cells.length) return index === 0 ? cells[0] : null;
    return cells[index];
  }
  function sortable(root) {
    root.querySelectorAll('table.sortable').forEach(function (table) {
      var headers = table.tHead.rows[0].cells;
      Array.prototype.forEach.call(headers, function (th, index) {
        var button = th.querySelector('button.sort');
        if (!button) return;
        button.addEventListener('click', function () {
          // First click: text A to Z, numbers (and the flag column, by severity) largest or worst first.
          var first = null;
          Array.prototype.some.call(table.tBodies[0].rows, function (r) { first = value(cellAt(r, index)); return first !== null; });
          var asc = th.getAttribute('aria-sort') !== 'ascending' && th.getAttribute('aria-sort') !== 'descending'
            ? (index === 0 || typeof first === 'string' || th.classList.contains('flagcol'))
            : th.getAttribute('aria-sort') === 'descending';
          Array.prototype.forEach.call(headers, function (h) { h.setAttribute('aria-sort', 'none'); });
          th.setAttribute('aria-sort', asc ? 'ascending' : 'descending');
          var body = table.tBodies[0];
          var rows = Array.prototype.slice.call(body.rows);
          rows.sort(function (a, b) {
            var x = value(cellAt(a, index)), y = value(cellAt(b, index));
            if (x === null && y === null) return 0;
            if (x === null) return 1;
            if (y === null) return -1;
            if (typeof x !== typeof y) { x = String(x); y = String(y); }
            return (x < y ? -1 : x > y ? 1 : 0) * (asc ? 1 : -1);
          });
          rows.forEach(function (r) { body.appendChild(r); });
          markCap(table);
        });
      });
    });
  }
  function dataRows(table) {
    return Array.prototype.filter.call(table.querySelectorAll('tbody tr'), function (tr) {
      return !tr.classList.contains('group-head') && !tr.classList.contains('row-note') && !tr.classList.contains('inspect-slot');
    });
  }
  function rowSearch(root) {
    root.querySelectorAll('input[data-filter]').forEach(function (input) {
      var tables = input.getAttribute('data-filter').split(/\s+/).map(function (id) {
        return document.getElementById(id);
      }).filter(Boolean);
      var table = tables[0];
      if (!table) return;
      // While a search hides rows, the count beside the table's title says "3 of 40" (when that count is the
      // table's rows, not its columns), and a search that hides them all says so under the table.
      var head = input.closest('.card-head');
      var badge = head && head.querySelector('h2 .count-badge');
      var total = dataRows(table).length;
      var said = badge ? badge.textContent : '';
      if (badge && Number((said.match(/^\d+/) || [''])[0]) !== total) badge = null;
      var none = document.createElement('p');
      none.className = 'no-rows';
      none.hidden = true;
      var box = table.closest('.table-scroll, .scroll-x') || table;
      box.parentNode.insertBefore(none, box.nextSibling);
      function matches(tr, words) {
        var name = tr.getAttribute('data-name') || '';
        return words.every(function (w) { return name.indexOf(w) !== -1; });
      }
      function filterRows(table, words) {
        var shown = 0;
        table.classList.toggle('searching', words.length > 0);
        Array.prototype.forEach.call(table.tBodies, function (body) {
          // A group whose heading matches keeps all its rows; the heading shows while any of its rows do.
          var heading = body.querySelector('tr.group-head');
          var whole = !words.length || (heading && matches(heading, words));
          Array.prototype.forEach.call(body.rows, function (tr) {
            if (tr === heading) return;
            // A row's note line (tr.row-note) and the inspect slot go with the row above them.
            if (tr.classList.contains('row-note') || tr.classList.contains('inspect-slot')) {
              var prev = tr.previousElementSibling;
              while (prev && (prev.classList.contains('row-note') || prev.classList.contains('inspect-slot'))) prev = prev.previousElementSibling;
              tr.hidden = !!(prev && prev.hidden);
              return;
            }
            tr.hidden = !whole && !matches(tr, words);
            if (!tr.hidden) shown++;
          });
          if (heading) heading.hidden = !whole && !body.querySelector('tr:not(.group-head):not(.row-note):not(.inspect-slot):not([hidden])');
        });
        return shown;
      }
      input.addEventListener('input', function () {
        // Use the same words in any order for both the summary and the full table.
        var words = input.value.trim().toLowerCase().split(/\s+/).filter(Boolean);
        var shown = tables.map(function (target) { return filterRows(target, words); })[0];
        if (badge) badge.textContent = words.length ? shown + ' of ' + total : said;
        none.hidden = !words.length || shown > 0;
        none.textContent = 'No rows match “' + input.value.trim() + '”.';
        if (window.officeSentryCompareSync) window.officeSentryCompareSync();
      });
    });
  }
  /* How well an item answers what was typed, or 0 when a word is missing. Each word counts for the best place it
   * was found: a whole word before the start of one before the inside of one, and a title before the words people
   * type for a report ("ca sessions") before its description. One or two letters inside a word only count in a
   * title, or "ca" would find every report about locations. The jump box ranks the same way (web/jump.py). */
  var FIELDS = [1, 0.75, 0.25];
  function relevance(name, words) {
    var fields = name.split(' | ').map(function (text) { return ' ' + text.replace(/[^a-z0-9]+/g, ' ') + ' ' + text + ' '; });
    var total = 0;
    var all = words.every(function (word, n) {
      var best = 0;
      fields.forEach(function (text, i) {
        var score = text.indexOf(' ' + word + ' ') !== -1 ? 3 : text.indexOf(' ' + word) !== -1 ? 2
          : text.indexOf(word) !== -1 && (word.length > 2 || !i) ? 1 : 0;
        best = Math.max(best, score * (FIELDS[i] || 0.25));
      });
      if (best && !n && fields[0].indexOf(' ' + word) === 0) total += 1;  // the first word typed starts the title
      total += best;
      return best > 0;
    });
    return all ? total : 0;
  }
  /* Put items in order of their score, each parent's among themselves; equal scores keep the page's own order. */
  function arrange(items, score) {
    var parents = [];
    items.forEach(function (el, i) {
      if (el.officeSentryOrder === undefined) el.officeSentryOrder = i;
      if (parents.indexOf(el.parentNode) === -1) parents.push(el.parentNode);
    });
    parents.forEach(function (parent) {
      var now = items.filter(function (el) { return el.parentNode === parent; });
      var next = now.slice().sort(function (a, b) { return score(b) - score(a) || a.officeSentryOrder - b.officeSentryOrder; });
      if (next.every(function (el, i) { return el === now[i]; })) return;
      var places = now.map(function (el) { return parent.insertBefore(document.createComment(''), el); });
      next.forEach(function (el, i) { parent.replaceChild(el, places[i]); });
    });
  }
  function reportSearch(root) {
    root.querySelectorAll('input[data-report-search]').forEach(function (input) {
      var list = document.getElementById(input.getAttribute('data-report-search'));
      if (!list) return;
      var none = list.parentNode.querySelector('.no-match');
      var best = null;  // what Enter opens
      function run() {
        var words = input.value.trim().toLowerCase().split(/\s+/).filter(Boolean), shown = 0;
        var groups = Array.prototype.slice.call(list.querySelectorAll('.report-group')), all = [];
        groups.forEach(function (group) {
          var searchOnly = group.hasAttribute('data-search-only'), visible = 0;
          var count = group.querySelector('h2 > .n');  // a section's count: how many of it match
          group.officeSentryScore = 0;
          group.querySelectorAll('[data-name]').forEach(function (item) {
            var score = words.length ? relevance(item.getAttribute('data-name'), words) : 0;
            item.officeSentryScore = score;
            item.hidden = words.length ? !score : searchOnly;
            all.push(item);
            if (item.hidden) return;
            visible++;
            group.officeSentryScore = Math.max(group.officeSentryScore, score);
          });
          group.hidden = !visible;
          shown += visible;
          if (!count) return;
          if (count.officeSentryAll === undefined) count.officeSentryAll = count.textContent;
          count.textContent = words.length ? visible : count.officeSentryAll;
        });
        function score(el) { return el.officeSentryScore; }
        arrange(all, score);
        arrange(groups, score);
        best = null;
        if (words.length) list.querySelectorAll('[data-name]').forEach(function (item) {
          if (!item.hidden && (!best || score(item) > score(best))) best = item;
        });
        if (none) none.hidden = shown > 0;
      }
      input.addEventListener('input', run);
      input.addEventListener('keydown', function (e) {  // Enter opens the best match
        if (e.key !== 'Enter') return;
        var first = best || Array.prototype.find.call(list.querySelectorAll('[data-name]'), function (el) { return !el.hidden && el.offsetParent; });
        var a = first && (first.tagName === 'A' ? first : first.querySelector('a'));
        if (a) { e.preventDefault(); a.click(); }
      });
      if (input.value) run();
    });
  }
  function autosubmit(root) {
    root.querySelectorAll('form[data-autosubmit]').forEach(function (form) {
      form.querySelector('select').addEventListener('change', function () { form.submit(); });
    });
  }
  function foldOnPhones(root) {
    // A long grouped table opens folded on a phone, as a list of headings; a linked group stays open.
    if (!window.matchMedia || !window.matchMedia('(max-width: 640px)').matches) return;
    root.querySelectorAll('table.grouped').forEach(function (table) {
      if (table.querySelectorAll('tbody.group tr:not(.group-head)').length <= 20) return;
      table.querySelectorAll('tbody.group').forEach(function (body) {
        if ('#' + body.id !== window.location.hash) fold(body, true);
      });
      var all = document.querySelector('button[data-groups="' + table.id + '"]');
      if (all) { all.setAttribute('aria-expanded', 'false'); all.querySelector('span').textContent = 'Expand all'; }
    });
  }
  /* Wide tables (.table-scroll). A table first tries to fit its card with its text wrapped, then with its
   * columns a little narrower (.snug). Still too wide, it scrolls sideways (.wide); far too wide, its columns
   * also take the room they need (.natural), since squeezing them saves no scrolling. .scrolled once it has
   * moved sideways, so the pinned first column shows its edge and nothing seems to slide under it unseen. */
  var NATURAL = 0.15;  // too wide by more than this share of the card
  function edges(box) {
    function over() { return box.scrollWidth - box.clientWidth; }
    box.classList.remove('wide', 'snug', 'natural');
    if (over() > 1) box.classList.add('snug');
    var left = over();
    if (left > 1) box.classList.add('wide');
    if (left > box.clientWidth * NATURAL) box.classList.replace('snug', 'natural');
    box.classList.toggle('scrolled', box.scrollLeft > 0);
  }
  function wide(root) { root.querySelectorAll('.table-scroll').forEach(edges); }
  document.addEventListener('scroll', function (e) {
    var box = e.target;
    if (box.classList && box.classList.contains('table-scroll')) box.classList.toggle('scrolled', box.scrollLeft > 0);
  }, true);
  document.addEventListener('toggle', function (e) {  // a list opened in a cell can widen its table
    var box = e.target.closest && e.target.closest('.table-scroll');
    if (box) edges(box);
  }, true);
  window.addEventListener('resize', function () { wide(document); });
  // The page first draws in a fallback font (font-display: swap) and the bundled fonts set text a little
  // differently, so a table that fitted then may not now: measure again once the fonts are in.
  if (document.fonts && document.fonts.ready) document.fonts.ready.then(function () { wide(document); });

  function init(root) { sortable(root); rowSearch(root); reportSearch(root); autosubmit(root); foldOnPhones(root); wide(root); }
  init(document);

  /* Row groups fold to their heading. Delegated, so groups loaded in place by a view work too. */
  function fold(body, folded) {
    body.classList.toggle('folded', folded);
    body.querySelector('[data-group]').setAttribute('aria-expanded', folded ? 'false' : 'true');
  }
  document.addEventListener('click', function (e) {
    var one = e.target.closest && e.target.closest('button[data-group]');
    if (one) { var body = one.closest('tbody'); fold(body, !body.classList.contains('folded')); return; }
    var all = e.target.closest && e.target.closest('button[data-groups]');
    if (!all) return;
    var table = document.getElementById(all.getAttribute('data-groups'));
    var folded = all.getAttribute('aria-expanded') === 'true';
    if (table) table.querySelectorAll('tbody.group').forEach(function (b) { fold(b, folded); });
    all.setAttribute('aria-expanded', folded ? 'false' : 'true');
    all.querySelector('span').textContent = folded ? 'Expand all' : 'Collapse all';
  });

  /* The Change report menu and the client switcher: their search box takes the typing as they open. */
  document.addEventListener('toggle', function (e) {
    var d = e.target;
    if ((d.id === 'report-switch' || d.id === 'client-switch') && d.open) { var f = d.querySelector('input[type=search]'); if (f) f.focus(); }
  }, true);
  /* Menus (<details class="menu">) close on Escape or a click outside. */
  document.addEventListener('click', function (e) {
    document.querySelectorAll('details.menu[open]').forEach(function (d) { if (!d.contains(e.target)) d.open = false; });
  });
  document.addEventListener('keydown', function (e) {
    if (e.key !== 'Escape') return;
    document.querySelectorAll('details.menu[open]').forEach(function (d) {
      // Chrome empties a search box on Escape without saying so: the picker opens on every report again.
      var find = d.querySelector('input[data-report-search]');
      if (find && find.value) { find.value = ''; find.dispatchEvent(new Event('input')); }
      d.open = false;
      d.querySelector('summary').focus();
    });
  });

  /* Copying a table (<button data-copy-rows="table-id">, app.js does the copying): the rows a person sees, after
   * the view's filters and a row search but including rows past "Show all" or in a folded group, under the
   * table's headings. As a table for a ticket, an email or Teams, and tab-separated for a spreadsheet. A row's
   * own buttons (the last column on Findings) and its note line stay behind; a long list in a cell is copied
   * whole, one item after another. A grouped table (data-group-name, the column its groups come from) gives
   * each row its group's heading as a first column, since the rows don't carry it, and a flag shown beside a
   * row's first value becomes a last column, Flag. */
  function cellText(cell) {
    var copy = cell.cloneNode(true);
    copy.querySelectorAll('.flag-pill, .sr-only, button, form').forEach(function (el) { el.remove(); });
    var list = copy.querySelector('ul.more-list');
    var text = list
      ? Array.prototype.map.call(list.children, function (li) { return li.textContent.trim(); }).join(', ')
      : copy.textContent;
    return text.replace(/\s+/g, ' ').replace(/‑/g, '-').trim();  // headings keep "sign-in" whole with U+2011
  }
  window.officeSentryRows = function (id) {
    var table = document.getElementById(id);
    if (!table || !table.tHead) return null;
    function kept(cells) {
      return Array.prototype.filter.call(cells, function (c) { return !c.classList.contains('row-action'); });
    }
    var group = table.getAttribute('data-group-name');
    var flags = !table.querySelector('th.flagcol') && table.querySelector('tbody .flag-pill');  // "Flag" beside the first value
    var heads = kept(table.tHead.rows[0].cells).map(cellText);
    var lines = dataRows(table).filter(function (tr) { return !tr.hidden; }).map(function (tr) {
      var cells = kept(tr.cells).map(cellText);
      var label = group && tr.parentNode.querySelector('.group-label');
      var pill = flags && tr.querySelector('.flag-pill');
      if (group) cells.unshift(label ? cellText(label) : '');
      if (flags) cells.push(pill ? cellText(pill) : '');
      return cells;
    });
    if (group) heads.unshift(group);
    if (flags) heads.push('Flag');
    if (!lines.length) return null;
    var grid = document.createElement('table');
    grid.setAttribute('border', '1');
    grid.setAttribute('cellpadding', '4');
    grid.style.borderCollapse = 'collapse';
    [heads].concat(lines).forEach(function (line, i) {
      var tr = grid.insertRow();
      line.forEach(function (text) {
        var cell = document.createElement(i ? 'td' : 'th');
        cell.textContent = text;
        tr.appendChild(cell);
      });
    });
    return {
      text: [heads].concat(lines).map(function (line) { return line.join('\t'); }).join('\n'),
      html: grid.outerHTML,
      rows: lines.length
    };
  };

  /* Long tables: the first rows of a stacked table, then a "Show all" button. */
  function rows(table) {
    return Array.prototype.filter.call(table.tBodies[0].rows, function (r) { return !r.classList.contains('group') && !r.classList.contains('row-note'); });
  }
  function markCap(table) {
    if (!table.classList.contains('capped')) return;
    var cap = Number(table.getAttribute('data-cap')) || CAP;
    var shown = 0;  // a group heading goes with the rows under it, a note line with the row above it
    Array.prototype.forEach.call(table.tBodies[0].rows, function (r) {
      var note = r.classList.contains('row-note');
      r.classList.toggle('over-cap', note ? shown > cap : shown >= cap);
      if (!r.classList.contains('group') && !note) shown++;
    });
  }
  function capRows(root) {
    // Grouped tables (several bodies) fold their groups instead.
    var tables = Array.prototype.filter.call(root.querySelectorAll('table.stack-sm'), function (table) {
      return table.tBodies.length === 1 && !table.classList.contains('grouped') && !table.hasAttribute('data-cap');
    });
    // A page of several long tables shows the first few rows of each, so the page reads as a summary
    // of its tables rather than one endless list: 5 on a phone, 10 on a laptop. One long table on its
    // own keeps 20 rows on a phone and all of them on a laptop.
    var long = tables.filter(function (table) { return rows(table).length > (phone.matches ? 8 : 15); });
    var several = long.length > 1;
    var cap = phone.matches ? (several ? FEW : CAP) : (several ? 10 : 0);
    if (!cap) return;
    long.forEach(function (table) {
      var n = rows(table).length;
      if (n <= cap + Math.max(3, cap / 4)) return;  // hiding a handful saves nothing
      table.setAttribute('data-cap', cap);
      table.classList.add('capped');
      markCap(table);
      // A few rows need no scroll box of their own; "Show all" gives the long table its box back.
      var box = table.closest('.table-scroll.tall');
      if (box) box.classList.remove('tall');
      var button = document.createElement('button');
      button.type = 'button';
      button.className = 'show-all';
      button.textContent = 'Show all ' + n + ' rows';
      button.addEventListener('click', function () {
        table.classList.remove('capped');
        rows(table).forEach(function (r) { r.classList.remove('over-cap'); });
        if (box) box.classList.add('tall');
        button.remove();
      });
      var after = table.closest('.table-scroll, .scroll-x') || table;
      after.parentNode.insertBefore(button, after.nextSibling);
    });
  }
  capRows(document);

  /* In-place views: fetch the linked page and swap <main>, keeping where the person was. */
  var main = document.querySelector('main');
  if (!main || !window.fetch || !window.DOMParser || !history.pushState) return;
  function state() {
    var s = { scroll: window.scrollY, menus: [], searches: {}, inner: {} };
    main.querySelectorAll('details.menu[open][id]').forEach(function (d) { s.menus.push(d.id); });
    main.querySelectorAll('input[data-filter]').forEach(function (i) { if (i.value) s.searches[i.getAttribute('data-filter')] = i.value; });
    main.querySelectorAll('.table-scroll[data-key]').forEach(function (el) { s.inner[el.getAttribute('data-key')] = el.scrollTop; });
    return s;
  }
  function restore(s) {
    s.menus.forEach(function (id) { var d = document.getElementById(id); if (d) d.open = true; });
    Object.keys(s.searches).forEach(function (id) {
      var input = main.querySelector('input[data-filter="' + id + '"]');
      if (input) { input.value = s.searches[id]; input.dispatchEvent(new Event('input')); }
    });
    Object.keys(s.inner).forEach(function (key) {
      var el = main.querySelector('.table-scroll[data-key="' + key + '"]');
      if (el) el.scrollTop = s.inner[key];
    });
    window.scrollTo(0, s.scroll);
  }
  // The address without its #place: a link to a place on this page fires popstate too, and must not fetch the page
  // again, which would lose what's typed and what's open.
  function page(href) { var url = new URL(href, window.location.href); return url.pathname + url.search; }
  var shown = page(window.location.href);
  function load(href, push, keep) {
    var before = keep ? state() : null;
    main.setAttribute('aria-busy', 'true');
    return fetch(href, { credentials: 'same-origin', headers: { 'X-Requested-With': 'fetch' } })
      .then(function (r) {
        if (!r.ok || r.redirected) throw new Error('reload');
        return r.text();
      })
      .then(function (html) {
        var doc = new DOMParser().parseFromString(html, 'text/html');
        var next = doc.querySelector('main');
        if (!next) throw new Error('reload');
        main.innerHTML = next.innerHTML;
        document.title = doc.title;
        shown = page(href);
        if (push) history.pushState({ view: true }, '', href);
        init(main);
        capRows(main);
        if (window.officeSentryHead) window.officeSentryHead();
        if (window.officeSentryCompare) window.officeSentryCompare();
        if (before) restore(before);
        main.removeAttribute('aria-busy');
      })
      .catch(function () { window.location.href = href; });
  }
  main.addEventListener('click', function (e) {
    var a = e.target.closest && e.target.closest('a[data-view]');
    if (!a || e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    var url = new URL(a.href, window.location.href);
    if (url.origin !== window.location.origin) return;
    e.preventDefault();
    // A headline figure jumps to its table; everything else stays where it is.
    var jump = a.classList.contains('tile') && url.hash;
    load(url.href, true, !jump).then(function () {
      if (jump) { var target = document.getElementById(url.hash.slice(1)); if (target) target.scrollIntoView(); }
    });
  });
  window.addEventListener('popstate', function () { if (page(window.location.href) !== shown) load(window.location.href, false, false); });
})();
