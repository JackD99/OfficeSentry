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
 *   keeping the scroll position, open menus, anything typed in a row search and the control in use (by its
 *   data-focus name). Plain links without JS.
 * Very long tables (web/first_rows.py): <table data-list="name" data-rest data-total="n"> holds only its first rows.
 *   Searching them asks the server for the matching rows of all of them (?find=name:words), which come back as
 *   <table data-found="words" data-matches="n">. Sorting one here, or a link to a group that isn't there yet, loads
 *   every row (?rows=name:all) in place first, and so does copying it. */
(function () {
  /* Every page loads this file (base.html); a page that also loads it gets one copy.
   * Long tables: a stacked table (table.stack-sm) shows its first rows, with "Show next 20" on a phone and
   * "Show all" under it (capRows). */
  if (window.officeSentryTables) return;
  window.officeSentryTables = true;
  var CAP = 20, FEW = 5, STEP = 20;
  var WHOLE = 500;  // rows that "Show all" fetches in one go; a longer table shows those here first
  var FIND_WAIT = 250;  // ms after the last key before a search asks the server
  var loadPage;  // loads this page with other rows in place (set with the in-place views, at the end)
  function partial(table) { return table.hasAttribute('data-rest') || table.hasAttribute('data-found'); }
  function listOf(table) { return table.getAttribute('data-list') || table.id; }
  /* This page with only the rows of one list that have these words, or with every row of it; every row of every list
   * without a list. */
  function rowsOf(list, words) {
    var url = new URL(window.location.href), q = url.searchParams;
    function others(key) {
      var kept = q.getAll(key).filter(function (v) { return list && v.indexOf(list + ':') !== 0; });
      q.delete(key);
      kept.forEach(function (v) { q.append(key, v); });
    }
    if (words !== '') others('rows');  // a search cleared: as much of the list as was open before it
    others('find');
    if (words) q.append('find', list + ':' + words); else if (words === undefined) q.append('rows', list ? list + ':all' : 'all');
    url.hash = '';
    return url.href;
  }
  var finding = null;  // the wait before a search asks the server
  /* Every row of a table that has only some here, in place: whether they came. */
  function every(table) {
    window.clearTimeout(finding);
    return loadPage(rowsOf(listOf(table)), table.closest('.table-card[id]'), 'Show every row');
  }
  window.officeSentryEvery = function (table) { return table && partial(table) ? every(table) : null; };
  var phone = window.matchMedia ? window.matchMedia('(max-width: 640px)') : { matches: false };
  /* What changed, for a screen reader: one live region for the page, which an in-place view doesn't replace. */
  var live = null, saying = null;
  function say(text, wait) {
    if (!live) {
      live = document.createElement('p');
      live.className = 'sr-only';
      live.setAttribute('role', 'status');
      document.body.appendChild(live);
    }
    window.clearTimeout(saying);
    saying = window.setTimeout(function () { live.textContent = text; }, wait || 50);
  }
  // No value to put in order: last whichever way a column is sorted (reports/views.py, NO_VALUE).
  var NO_VALUE = /^(|–|-|never|unknown|not known|not collected|not read|not checked)$/i;
  function value(cell) {
    if (!cell) return null;
    var raw = cell.hasAttribute('data-sort') ? cell.getAttribute('data-sort') : cell.textContent.trim();
    if (NO_VALUE.test(raw)) return null;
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
          if (partial(table)) {  // only some rows are here: the order is worked out over all of them
            every(table).then(function (loaded) {
              var whole = loaded && document.getElementById(table.id);
              var same = whole && whole.tHead.rows[0].cells[index].querySelector('button.sort');
              if (same && !partial(whole)) same.click();
            });
            return;
          }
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
          showCap(table);
        });
      });
    });
  }
  function heads(tr) { return tr.classList.contains('group') || tr.classList.contains('status-row'); }  // a heading between rows
  function dataRows(table) {
    return Array.prototype.filter.call(table.querySelectorAll('tbody tr'), function (tr) {
      return !tr.classList.contains('group-head') && !heads(tr) && !tr.classList.contains('row-note') && !tr.classList.contains('inspect-slot');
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
      var total = Number(table.getAttribute('data-total')) || dataRows(table).length;
      var said = badge ? badge.textContent : '';
      if (badge && Number((said.match(/^\d+/) || [''])[0]) !== total) badge = null;
      var none = document.createElement('p');
      none.className = 'no-rows';
      none.hidden = true;
      var box = table.closest('.table-scroll, .scroll-x') || table;
      box.parentNode.insertBefore(none, box.nextSibling);
      function matches(tr, words, also) {  // also: what the row's heading says, which counts for each of its rows
        var name = (tr.getAttribute('data-name') || '') + (also ? ' ' + also : '');
        return words.every(function (w) { return name.indexOf(w) !== -1; });
      }
      function filterRows(table, words) {
        var shown = 0;
        table.classList.toggle('searching', words.length > 0);
        Array.prototype.forEach.call(table.tBodies, function (body) {
          // A group whose heading matches keeps all its rows; the heading shows while any of its rows do.
          var heading = body.querySelector('tr.group-head, tr.status-row');
          var said = heading && heading.getAttribute('data-name');
          Array.prototype.forEach.call(body.rows, function (tr) {
            if (tr === heading) return;
            // A row's note line (tr.row-note) and the inspect slot go with the row above them.
            if (tr.classList.contains('row-note') || tr.classList.contains('inspect-slot')) {
              var prev = tr.previousElementSibling;
              while (prev && (prev.classList.contains('row-note') || prev.classList.contains('inspect-slot'))) prev = prev.previousElementSibling;
              tr.hidden = !!(prev && prev.hidden);
              return;
            }
            tr.hidden = !!words.length && !matches(tr, words, said);
            if (!tr.hidden) shown++;
          });
          if (heading) heading.hidden = !!words.length && !body.querySelector('tr:not(.group-head):not(.status-row):not(.row-note):not(.inspect-slot):not([hidden])');
        });
        return shown;
      }
      input.addEventListener('input', function () {
        // Use the same words in any order for both the summary and the full table.
        var words = input.value.trim().toLowerCase().split(/\s+/).filter(Boolean);
        window.clearTimeout(finding);
        // Only some rows are here: the server looks through all of them, and what it finds replaces these.
        var asked = table.getAttribute('data-found') || '';
        if (partial(table) && words.join(' ') !== asked) {
          finding = window.setTimeout(function () {
            loadPage(rowsOf(listOf(table), words.join(' ')), input.closest('.table-card[id]'), 'Search every row');
          }, FIND_WAIT);
          return;
        }
        var shown = tables.map(function (target) { return filterRows(target, words); })[0];
        if (asked) shown = Number(table.getAttribute('data-matches'));  // with those the page has no room for
        // A search starts from the first matches again; cleared, the table is as it was before it.
        tables.forEach(function (target) { if (target.cap) { target.cap.found = target.cap.first; showCap(target); } });
        if (badge) badge.textContent = words.length ? shown + ' of ' + total : said;
        none.hidden = !words.length || shown > 0;
        none.textContent = 'No rows match “' + input.value.trim() + '”.';
        if (!input.quiet) say(!words.length ? counted(total, 'row') : shown ? shown + ' of ' + counted(total, 'row') : 'No matching rows', 600);
        if (window.officeSentryCompareSync) window.officeSentryCompareSync();
      });
      // A page opened at a search has its words in the box.
      if (table.hasAttribute('data-found') && !input.value) {
        input.value = table.getAttribute('data-found');
        input.quiet = true;
        input.dispatchEvent(new Event('input'));
        input.quiet = false;
      }
    });
  }
  /* How well an item answers what was typed, or 0 when a word is missing. Each word counts for the best place it
   * was found: a whole word before the start of one before the inside of one, and a title before the words people
   * type for a report ("ca sessions") before its description. One or two letters inside a word only count in a
   * title, or "ca" would find every report about locations. The jump box ranks the same way (web/jump.py). */
  var FIELDS = [1, 0.75, 0.25];
  var LINKING = ("a an and any are at been being can do does find for from has hasn't have haven't how i'm in is " +
    "isn't it it's many much need needs no not of on our show still that the their there they this to what what's " +
    "when where which who who's whose with without").split(' ');  // typed.py has the same
  /* The words typed, without those that only join the others ("malware on laptops") or ask the question ("who
   * hasn't"). The last stays: it may be the start of a longer one. */
  function typedWords(text) {
    return text.trim().toLowerCase().replace(/\u2019/g, "'").replace(/\?+$/, '').split(/\s+/).filter(function (word, i, all) {
      return word && (i === all.length - 1 || LINKING.indexOf(word) === -1);
    });
  }
  function relevance(name, words) {
    var fields = name.split(' | ').map(function (text) { return ' ' + text.replace(/[^a-z0-9]+/g, ' ') + ' ' + text + ' '; });
    var total = 0;
    var all = words.every(function (word, n) {
      var best = 0, one = word.length > 2 && word.slice(-1) === 's' ? word.slice(0, /(x|ch|sh|ss)es$/.test(word) ? -2 : -1) : '';  // "pcs" finds "pc"
      fields.forEach(function (text, i) {
        var score = text.indexOf(' ' + word + ' ') !== -1 ? 3 : text.indexOf(' ' + word) !== -1 || one && text.indexOf(' ' + one + ' ') !== -1 ? 2
          : text.indexOf(word) !== -1 && (word.length > 2 || !i) ? 1 : 0;
        best = Math.max(best, score * (FIELDS[i] || 0.25));
      });
      if (best && !n && fields[0].indexOf(' ' + word) === 0) total += 1;  // the first word typed starts the title
      total += best;
      return best > 0;
    });
    return all ? total : 0;
  }
  /* A question no report answers to the word still shows the nearest: what matches the most of its words, half of
   * them at least. */
  function nearest(items, words) {
    var most = Math.max(1, Math.ceil(words.length / 2));
    var found = items.map(function (item) {
      var scores = words.map(function (word) { return relevance(item.getAttribute('data-name'), [word]); }).filter(Boolean);
      return { item: item, n: scores.length, score: scores.reduce(function (a, b) { return a + b; }, 0) };
    });
    found.forEach(function (f) { most = Math.max(most, f.n); });
    return found.filter(function (f) { return f.n >= most; });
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
      var none = list.parentNode.querySelector('.no-match'), near = list.parentNode.querySelector('[data-near]');
      var best = null;  // what Enter opens
      function run() {
        var words = typedWords(input.value), shown = 0;
        list.classList.toggle('searching', words.length > 0);  // a row each, with what it shows (shared.css)
        var groups = Array.prototype.slice.call(list.querySelectorAll('.report-group')), all = [];
        var items = Array.prototype.slice.call(list.querySelectorAll('.report-group [data-name]'));
        items.forEach(function (item) { item.officeSentryScore = words.length ? relevance(item.getAttribute('data-name'), words) : 0; });
        var close = near && words.length > 1 && !items.some(score) ? nearest(items, words) : [];
        close.forEach(function (f) { f.item.officeSentryScore = f.score; });
        if (near) near.hidden = !close.length;
        groups.forEach(function (group) {
          var searchOnly = group.hasAttribute('data-search-only'), visible = 0;
          var count = group.querySelector('h2 .n');  // a section's count: how many of it match
          group.officeSentryScore = 0;
          group.querySelectorAll('[data-name]').forEach(function (item) {
            item.hidden = words.length ? !score(item) : searchOnly;
            all.push(item);
            if (item.hidden) return;
            visible++;
            group.officeSentryScore = Math.max(group.officeSentryScore, score(item));
          });
          group.hidden = !visible;
          if (group.tagName === 'DETAILS') {  // the reports with nothing to say: open while something in it matches
            if (group.officeSentryOpen === undefined) group.officeSentryOpen = group.open;
            group.open = words.length ? visible > 0 : group.officeSentryOpen;
            if (!words.length) group.officeSentryOpen = undefined;
          }
          shown += visible;
          if (!count) return;
          if (count.officeSentryAll === undefined) count.officeSentryAll = count.textContent;
          count.textContent = words.length ? visible : count.officeSentryAll;
        });
        function score(el) { return el.officeSentryScore; }
        arrange(all, score);
        arrange(groups, score);
        // The person's own reports lead, unless the whole list has a better match than they do.
        var blocks = Array.prototype.slice.call(list.querySelectorAll('.report-own, .report-all'));
        blocks.forEach(function (block) {
          block.officeSentryScore = Math.max.apply(null, [0].concat(Array.prototype.map.call(block.querySelectorAll('.report-group'), score)));
        });
        arrange(blocks, score);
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
  /* The line above a list of report names: what the one under the pointer, or the keyboard, shows, until both have
   * left the list. Its button puts every description beside its name, and this browser remembers that. */
  function about(root) {
    root.querySelectorAll('[data-about]').forEach(function (line) {
      var list = document.getElementById(line.getAttribute('data-about'));
      if (!list) return;
      var rest = line.querySelector('p'), tells = line.querySelector('.tells'), button = line.querySelector('[data-describe]');
      var kept = 'office-sentry-describe-' + list.id;
      function describe(on) {
        list.classList.toggle('one-by-one', on);
        button.textContent = on ? 'Hide descriptions' : 'Show descriptions';
        if (on) back();
      }
      function back() { rest.hidden = false; tells.hidden = true; }
      function tell(e) {
        var item = e.target.closest('li[data-name]'), text = item && item.querySelector('.desc');
        if (!text || list.matches('.one-by-one, .searching')) return;
        var name = document.createElement('strong');
        name.textContent = item.querySelector('.title').textContent;
        tells.replaceChildren(name, ' ' + text.textContent.trim());
        rest.hidden = true;
        tells.hidden = false;
      }
      list.addEventListener('mouseover', tell);
      list.addEventListener('focusin', tell);
      list.addEventListener('mouseleave', back);
      list.addEventListener('focusout', function (e) { if (!list.contains(e.relatedTarget)) back(); });
      button.hidden = false;
      button.addEventListener('click', function () {
        var on = !list.classList.contains('one-by-one');
        describe(on);
        try { localStorage.setItem(kept, on ? '1' : ''); } catch (e) { /* not kept */ }
      });
      try { if (localStorage.getItem(kept)) describe(true); } catch (e) { /* names only */ }
    });
  }
  function autosubmit(root) {
    root.querySelectorAll('form[data-autosubmit]').forEach(function (form) {
      form.querySelector('select').addEventListener('change', function () { form.submit(); });
    });
  }
  function foldOnPhones(root) {
    // A long grouped table opens folded on a phone, as a list of headings; a linked group stays open, and so does the
    // first one when it's short, so there's something to act on without opening anything.
    if (!window.matchMedia || !window.matchMedia('(max-width: 640px)').matches) return;
    root.querySelectorAll('table.grouped').forEach(function (table) {
      if (table.querySelectorAll('tbody.group tr:not(.group-head)').length <= 20) return;
      table.querySelectorAll('tbody.group').forEach(function (body, i) {
        if (!i && body.querySelectorAll('tr:not(.group-head):not(.row-note):not(.inspect-slot)').length <= FEW) return;
        if ('#' + body.id !== window.location.hash) fold(body, true);
      });
      var all = document.querySelector('button[data-groups="' + table.id + '"]');
      if (all) { all.setAttribute('aria-expanded', 'false'); all.querySelector('span').textContent = 'Expand all'; }
    });
  }
  /* Wide tables (.table-scroll). A table first tries to fit its card with its text wrapped, then with its
   * columns a little narrower (.snug), then narrower again (.tight). Still too wide, it scrolls sideways (.wide);
   * far too wide, its columns also take the room they need (.natural), since squeezing them saves no scrolling.
   * .scrolled once it has moved sideways, so the pinned first column shows its edge and nothing seems to slide
   * under it unseen; .unpinned where the pinned columns would take most of the card. */
  var NATURAL = 0.15;  // too wide by more than this share of the card
  var NARROW = 900;    // a card this narrow closes its columns right up before it scrolls
  var PINNED = 0.45;   // the most of the card that columns that stay put may take
  function edges(box) {
    function over() { return box.scrollWidth - box.clientWidth; }
    box.measuredAt = box.offsetWidth;
    box.classList.remove('wide', 'snug', 'tight', 'natural', 'unpinned');
    if (over() > 1) box.classList.add('snug');
    var left = over();
    if (left > 1 && (box.clientWidth < NARROW || left <= box.clientWidth * NATURAL)) {
      box.classList.add('tight');
      atSigns(box);
      if (over() > 1) box.classList.remove('tight'); else left = 0;
    }
    if (left > 1) {
      box.classList.add('wide');
      if (left > box.clientWidth * NATURAL) box.classList.replace('snug', 'natural');
      box.style.setProperty('--box-w', box.clientWidth + 'px');
      box.classList.toggle('unpinned', pinned(box) > box.clientWidth * PINNED);
    }
    box.classList.toggle('scrolled', box.scrollLeft > 0);
  }
  /* The page keeps a shorter address whole. In a narrowed column it breaks after its "@", not at any letter: a
     <wbr> that only counts while the table is .tight (app.css). */
  function atSigns(box) {
    if (box.atSigns) return;
    box.atSigns = true;
    var texts = document.createTreeWalker(box, NodeFilter.SHOW_TEXT), found = [], at;
    while (texts.nextNode()) if (/\S@\S/.test(texts.currentNode.data)) found.push(texts.currentNode);
    found.forEach(function (text) {
      while ((at = text.data.search(/\S@\S/)) >= 0) {
        text = text.splitText(at + 2);
        var br = document.createElement('wbr');
        br.className = 'at';
        text.parentNode.insertBefore(br, text);
      }
    });
  }
  /* How much of the box the columns that stay put take up. */
  function pinned(box) {
    var row = box.querySelector('thead tr'), wide = 0;
    if (row) Array.prototype.forEach.call(row.cells, function (th) { if (getComputedStyle(th).left !== 'auto') wide += th.offsetWidth; });
    return wide;
  }
  function wide(root) { root.querySelectorAll('.table-scroll').forEach(function (box) { edges(box); if (watch) watch.observe(box); }); }
  document.addEventListener('scroll', function (e) {
    var box = e.target;
    if (box.classList && box.classList.contains('table-scroll')) box.classList.toggle('scrolled', box.scrollLeft > 0);
  }, true);
  document.addEventListener('toggle', function (e) {  // a list opened in a cell can widen its table
    var box = e.target.closest && e.target.closest('.table-scroll');
    if (box) edges(box);
  }, true);
  /* A card changes width with the window, and when a panel opens beside it or the menu folds. */
  var watch = window.ResizeObserver && new ResizeObserver(function (seen) {
    seen.forEach(function (one) {
      if (one.target.measuredAt !== one.target.offsetWidth) edges(one.target);
    });
  });
  if (!watch) window.addEventListener('resize', function () { wide(document); });
  // The page first draws in a fallback font (font-display: swap) and the bundled fonts set text a little
  // differently, so a table that fitted then may not now: measure again once the fonts are in.
  if (document.fonts && document.fonts.ready) document.fonts.ready.then(function () { wide(document); });
  // The scripts after this one hide long tables' extra rows and close comparisons up, which changes what fits. The
  // fonts can come in before those have run, so measure once more after the last of them.
  document.addEventListener('DOMContentLoaded', function () { wide(document); });

  function init(root) { sortable(root); rowSearch(root); reportSearch(root); about(root); autosubmit(root); foldOnPhones(root); wide(root); }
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
  /* The line of reports with nothing to say is the last in its list: opening it brings what's in it into view. */
  document.addEventListener('toggle', function (e) {
    var d = e.target;
    if (d.matches && d.matches('details.set-aside') && d.open && !d.closest('.searching')) d.scrollIntoView({ block: 'nearest' });
  }, true);
  /* Menus (<details class="menu">) close on Escape, on a click outside and when another one opens. */
  document.addEventListener('toggle', function (e) {
    var opened = e.target;
    if (!opened.matches || !opened.matches('details.menu') || !opened.open) return;
    document.querySelectorAll('details.menu[open]').forEach(function (d) { if (d !== opened && !d.contains(opened) && !opened.contains(d)) d.open = false; });
    var panel = opened.querySelector('.menu-panel');
    if (!panel) return;
    panel.classList.remove('to-left');
    if (panel.getBoundingClientRect().right > document.documentElement.clientWidth) panel.classList.add('to-left');
  }, true);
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
  window.officeSentryRows = function (id, page) {
    var table = (page || document).getElementById(id);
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
      rows: lines.length,
      columns: heads.length,
      // More than rows while only the first are here: of those searched for, or of every one.
      total: table.hasAttribute('data-rest') && Number(table.getAttribute('data-matches') || table.getAttribute('data-total')) || lines.length
    };
  };

  /* The same for a table with only some of its rows here, from the server and without changing the page; null when they
   * are all here. */
  window.officeSentryAllRows = function (id) {
    var table = document.getElementById(id);
    if (!table || !table.hasAttribute('data-rest') || !window.fetch || !window.DOMParser) return null;
    var url = new URL(rowsOf(listOf(table))), found = table.getAttribute('data-found');
    if (found) url.searchParams.append('find', listOf(table) + ':' + found);
    return fetch(url.href, { credentials: 'same-origin', headers: { 'X-Requested-With': 'fetch' } })
      .then(function (r) { if (!r.ok || r.redirected) throw new Error('unavailable'); return r.text(); })
      .then(function (html) {
        var rows = window.officeSentryRows(id, new DOMParser().parseFromString(html, 'text/html'));
        if (!rows) throw new Error('unavailable');
        return rows;
      });
  };

  /* Long tables: the first rows of a stacked table, then "Show next 20" on a phone and "Show all". Both count
   * the rows a search leaves, and opening every match of a search doesn't open the whole table behind it.
   * table.cap: rows shown at first, now (shown) and while searching (found), and the buttons under the table. */
  function counted(n, noun) { return n.toLocaleString('en-GB') + ' ' + noun + (n === 1 ? '' : noun === 'match' ? 'es' : 's'); }
  function follows(tr) { return tr.classList.contains('row-note') || tr.classList.contains('inspect-slot'); }
  function rows(table) {
    return Array.prototype.filter.call(table.tBodies[0].rows, function (r) { return !heads(r) && !follows(r); });
  }
  function searching(table) { return table.classList.contains('searching'); }
  function showCap(table) {
    var cap = table.cap;
    if (!cap) return;
    var limit = searching(table) ? cap.found : cap.shown, n = 0;
    Array.prototype.forEach.call(table.tBodies[0].rows, function (r) {
      // A group heading goes with the rows under it; a note line and the inspect slot with the row above.
      r.classList.toggle('over-cap', follows(r) ? n > limit : n >= limit);
      if (!r.hidden && !heads(r) && !follows(r)) n++;
    });
    var left = n - limit;
    // A few rows need no scroll box of their own; the whole of a long table gets its box back.
    if (cap.box) cap.box.classList.toggle('tall', left <= 0 && n > 12);
    cap.next.hidden = !phone.matches || left <= STEP;
    cap.all.hidden = left <= 0;
    var noun = searching(table) ? 'match' : 'row', total = cap.rest ? Number(table.getAttribute('data-matches') || table.getAttribute('data-total')) : n;
    cap.whole = !!cap.rest && total <= WHOLE;
    cap.all.textContent = cap.rest && !cap.whole ? 'Show ' + n.toLocaleString('en-GB') + ' of ' + counted(total, noun) : 'Show all ' + counted(total, noun);
    if (cap.rest) cap.rest.hidden = left > 0;
  }
  function showMore(table, more) {
    var cap = table.cap, which = searching(table) ? 'found' : 'shown', from = cap[which];
    cap[which] = more ? from + more : Infinity;
    if (!more && cap.whole) { cap.rest.querySelector('.show-every').click(); return; }  // the others are fetched too
    var visible = rows(table).filter(function (r) { return !r.hidden; });
    showCap(table);
    say('Showing ' + Math.min(cap[which], visible.length) + ' of ' + counted(visible.length, searching(table) ? 'match' : 'row'));
    // The keyboard carries on from the first row that appeared.
    var cell = visible[from] && visible[from].cells[0];
    if (cell) { cell.tabIndex = -1; cell.focus({ preventScroll: true }); }
  }
  function capRows(root) {
    // Grouped tables (several bodies) fold their groups instead.
    var tables = Array.prototype.filter.call(root.querySelectorAll('table.stack-sm, table.brief'), function (table) {
      return table.tBodies.length === 1 && !table.classList.contains('grouped') && !table.hasAttribute('data-cap') && !table.cap;
    });
    // A page of several long tables shows the first few rows of each, so the page reads as a summary
    // of its tables rather than one endless list: 5 on a phone, 10 on a laptop. One long table on its
    // own keeps 20 rows on a phone and all of them on a laptop.
    var long = tables.filter(function (table) { return rows(table).length > (phone.matches ? 8 : 15); });
    var several = long.length > 1;
    var first = phone.matches ? (several ? FEW : CAP) : (several ? 10 : 0);
    if (!first) return;
    long.forEach(function (table) {
      if (rows(table).length <= first + Math.max(3, first / 4)) return;  // hiding a handful saves nothing
      function button(text, more) {
        var b = document.createElement('button');
        b.type = 'button';
        b.className = 'show-all';
        b.textContent = text;
        b.addEventListener('click', function () { showMore(table, more); });
        after.parentNode.insertBefore(b, after.nextSibling);
        return b;
      }
      var after = table.closest('.table-scroll, .scroll-x') || table;
      // A very long table has only its first rows here, and its own link to the others, which waits its turn.
      var rest = table.hasAttribute('data-rest') && after.parentNode.querySelector('.show-rest');
      var all = button('Show all', 0);
      table.cap = { first: first, shown: first, found: first, box: table.closest('.table-scroll.tall'), all: all, rest: rest, next: button('Show next ' + STEP, STEP) };
      table.classList.add('capped');
      showCap(table);
    });
  }
  capRows(document);

  /* In-place views: fetch the linked page and swap <main>, keeping where the person was. */
  var main = document.querySelector('main');
  loadPage = function (href) { window.location.href = href; return Promise.resolve(false); };
  if (!main || !window.fetch || !window.DOMParser || !history.pushState) return;
  /* The control in use, so it can be found again in the page that replaces this one: by its data-focus name, or
   * its words, inside the menu, table or card it's in. */
  function named(el) {
    return el.getAttribute('data-focus') || (el.matches('input[data-filter]') ? 'search' : (el.getAttribute('aria-label') || el.textContent).replace(/\s+/g, ' ').trim());
  }
  function place(el) {
    if (!el || el === main || !main.contains(el)) return null;
    var menu = el.closest('details.menu[id]'), table = el.closest('table[id]'), card = el.closest('.table-card[id]');
    var scope = menu || table || card;
    return { name: named(el), scope: scope && scope.id, menu: menu && menu.id, card: card && card.id, caret: el.selectionStart };
  }
  /* Back and Forward to a #place take the focus off the control before saying so: the last one used stands in. */
  var used = null, popped = null, returning = false;
  main.addEventListener('focusin', function (e) { used = place(e.target); });
  function heading(card) {
    var h = card && card.querySelector('h2');
    if (h) h.tabIndex = -1;
    return h;
  }
  function refocus(was) {
    if (!was) return;
    var scope = (was.scope && document.getElementById(was.scope)) || main;
    var found = Array.prototype.slice.call(scope.querySelectorAll('a[href], button, input, summary, [data-focus]'));
    function pick(test) { return found.filter(function (el) { return test(el) && el.getClientRects().length; })[0]; }
    // A column at the end of the list has no arrow that way any more: stay on that column.
    var column = /^(up|down|col):/.test(was.name) && was.name.replace(/^\w+:/, ':');
    var filter = was.card && document.getElementById(was.card.replace(/^t-/, 'filter-'));
    var el = pick(function (x) { return named(x) === was.name; }) ||
      (column && pick(function (x) { var n = x.getAttribute('data-focus'); return n && n.slice(n.indexOf(':')) === column; })) ||
      // The first or last change on a graph has only the other way to go.
      (/^graph-(earlier|later)$/.test(was.name) && pick(function (x) { return /^graph-(earlier|later)$/.test(named(x)); })) ||
      (was.menu && document.querySelector('#' + CSS.escape(was.menu) + ' > summary')) ||
      (filter && filter.querySelector('summary')) ||
      heading(was.card && document.getElementById(was.card));
    if (!el) return;
    el.focus({ preventScroll: true });
    if (was.name === 'search' && el.setSelectionRange) el.setSelectionRange(was.caret, was.caret);
    var panel = el.closest('.menu-panel');  // an option that moved down a long menu stays in sight
    if (!panel) return;
    var a = el.getBoundingClientRect(), b = panel.getBoundingClientRect();
    if (a.top < b.top) panel.scrollTop -= b.top - a.top + 8;
    else if (a.bottom > b.bottom) panel.scrollTop += a.bottom - b.bottom + 8;
  }
  function state() {
    var s = { scroll: window.scrollY, menus: {}, kept: {}, searches: {}, inner: {}, caps: {}, focus: returning || document.activeElement === document.body ? popped : place(document.activeElement) };
    main.querySelectorAll('details.menu[open][id], details.graph-steps[open][id]').forEach(function (d) {
      var panel = d.querySelector('.menu-panel');
      s.menus[d.id] = panel ? panel.scrollTop : 0;
    });
    main.querySelectorAll('details[data-kept][id]').forEach(function (d) { s.kept[d.id] = d.open; });
    main.querySelectorAll('input[data-filter]').forEach(function (i) { if (i.value || i === document.activeElement) s.searches[i.getAttribute('data-filter')] = i.value; });
    main.querySelectorAll('.table-scroll[data-key]').forEach(function (el) { s.inner[el.getAttribute('data-key')] = [el.scrollLeft, el.scrollTop]; });
    main.querySelectorAll('table[id]').forEach(function (t) { if (t.cap) s.caps[t.id] = [t.cap.shown, t.cap.found]; });
    return s;
  }
  function restore(s) {
    Object.keys(s.kept).forEach(function (id) {
      var d = document.getElementById(id);
      if (d) d.open = s.kept[id];
    });
    Object.keys(s.menus).forEach(function (id) {
      var d = document.getElementById(id), panel = d && d.querySelector('.menu-panel');
      if (d) d.open = true;
      if (panel) panel.scrollTop = s.menus[id];
    });
    Object.keys(s.searches).forEach(function (id) {
      var input = main.querySelector('input[data-filter="' + id + '"]');
      if (input) { input.value = s.searches[id]; input.quiet = true; input.dispatchEvent(new Event('input')); input.quiet = false; }
    });
    Object.keys(s.caps).forEach(function (id) {
      var table = document.getElementById(id);
      if (table && table.cap) { table.cap.shown = s.caps[id][0]; table.cap.found = s.caps[id][1]; showCap(table); }
    });
    main.querySelectorAll('.table-scroll[data-key]').forEach(function (el) {
      var at = s.inner[el.getAttribute('data-key')];
      if (at) { el.scrollLeft = at[0]; el.scrollTop = at[1]; }
    });
    refocus(s.focus);
    window.scrollTo(0, s.scroll);
  }
  /* "Updating results" beside the count, once a change has taken long enough to notice. */
  function busy(card) {
    main.setAttribute('aria-busy', 'true');
    return window.setTimeout(function () {
      var h = card && card.querySelector('h2');
      if (h && !h.querySelector('.results-state')) {
        var note = document.createElement('span');
        note.className = 'results-state';
        note.textContent = 'Updating results…';
        h.appendChild(note);
      }
      say('Updating results');
    }, 400);
  }
  function settled(timer) {
    window.clearTimeout(timer);
    main.removeAttribute('aria-busy');
    main.querySelectorAll('.results-state').forEach(function (n) { n.remove(); });
  }
  /* The rows stay as they were when a change couldn't load, and say so, with a way to try it again. */
  function failed(card, what, again) {
    var text = (what ? "Couldn't apply “" + what + '”.' : "Couldn't update these results.") + ' The rows are the ones from before. ';
    var bar = document.createElement('p');
    bar.className = 'results-failed';
    bar.textContent = text;
    var button = document.createElement('button');
    button.type = 'button';
    button.className = 'btn sm';
    button.textContent = 'Try again';
    button.addEventListener('click', again);
    bar.appendChild(button);
    var head = card && card.querySelector('.card-head');
    if (head) head.parentNode.insertBefore(bar, head.nextSibling); else main.insertBefore(bar, main.firstChild);
    say(text);
  }
  function words(a) {
    if (a.hasAttribute('aria-label')) return a.getAttribute('aria-label');
    var copy = a.cloneNode(true);
    copy.querySelectorAll('.sr-only, .n, [aria-hidden]').forEach(function (el) { el.remove(); });
    return copy.textContent.replace(/\s+/g, ' ').trim();
  }
  /* A page's address without its #place or the row whose details are open over it (rows.js). */
  function page(href) {
    var url = new URL(href, window.location.href);
    url.searchParams.delete('row');
    return url.origin + url.pathname + url.search;
  }
  var latest = 0, request = null, showing = page(window.location.href);
  /* push: add the page to the history; keep: stay where the person was; from: the table card that asked, and
   * its words (what), and done: what the change did, for a screen reader. Only the newest request counts: an older one is dropped,
   * answered or not. */
  function load(href, push, keep, from, what, done) {
    var mine = ++latest;
    if (request) request.abort();
    request = window.AbortController ? new AbortController() : null;
    main.querySelectorAll('.results-failed').forEach(function (n) { n.remove(); });
    if (load.timer) settled(load.timer);
    var id = from && from.id, card = from || main.querySelector('.table-card');
    var timer = load.timer = busy(card);
    return fetch(href, { credentials: 'same-origin', headers: { 'X-Requested-With': 'fetch' }, signal: request ? request.signal : undefined })
      .then(function (r) {
        if (r.status >= 500) throw new Error('unavailable');
        if (!r.ok || r.redirected) return null;  // signed out, or a page that says why: go there
        return r.text();
      }, function () { throw new Error('unavailable'); })
      .then(function (html) {
        if (mine !== latest) return false;
        var doc = html && new DOMParser().parseFromString(html, 'text/html');
        var next = doc && doc.querySelector('main');
        if (!next) { window.location.href = href; return false; }
        settled(timer);
        var before = keep ? state() : null;
        main.innerHTML = next.innerHTML;
        document.title = doc.title;
        if (push) history.pushState({ view: true }, '', href);
        showing = page(href);
        init(main);
        capRows(main);
        if (window.officeSentryHead) window.officeSentryHead();
        if (window.officeSentryRowLinks) window.officeSentryRowLinks();
        if (window.officeSentryCharts) window.officeSentryCharts(main);
        if (window.officeSentryCompare) window.officeSentryCompare();
        if (before) restore(before);
        document.dispatchEvent(new Event('rows-loaded'));
        var badge = (id && document.getElementById(id) || main).querySelector('.table-card h2 .count-badge, h2 .count-badge');
        say((done ? done + '. ' : '') + (badge && /^\d/.test(badge.textContent) ? badge.textContent.trim() + ' rows' : done ? '' : 'Updated'));
        return true;
      })
      .catch(function (e) {
        if (mine !== latest) return false;
        if (e.message !== 'unavailable') { window.location.href = href; return false; }
        settled(timer);
        failed(card, what, function () { load(href, push, keep, from, what, done); });
        return false;
      });
  }
  main.addEventListener('click', function (e) {
    var a = e.target.closest && e.target.closest('a[data-view]');
    if (!a || e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    var url = new URL(a.href, window.location.href);
    if (url.origin !== window.location.origin) return;
    e.preventDefault();
    // A headline figure jumps to its table and a group's "more" to that group; everything else stays where it is.
    // Back comes to this link again, where the page was.
    history.replaceState(Object.assign({ view: true }, history.state, { used: place(a), scroll: window.scrollY }), '');
    var jump = (a.matches('.tile, .tile-rows, .graph-rows') || a.closest('tr.row-note, .report-answer')) && url.hash;
    load(url.href, true, !jump, a.closest('.table-card[id]'), words(a), a.getAttribute('data-done')).then(function (loaded) {
      // What a control opened somewhere else on the page (data-place) comes into sight; the control keeps the focus.
      var opened = loaded && a.dataset.place && document.getElementById(a.dataset.place);
      if (opened) opened.scrollIntoView({ block: opened.offsetHeight > window.innerHeight ? 'start' : 'nearest' });
      var target = loaded && jump && document.getElementById(url.hash.slice(1));
      if (!target) return;
      unfold(target);
      target.scrollIntoView();
      var h = target.matches('tbody') ? target.querySelector('.group-toggle') : heading(target);
      if (h) h.focus({ preventScroll: true });
    });
  });
  window.addEventListener('popstate', function (e) {
    if (page(window.location.href) === showing) return;  // a #place on this page, or a row's details (rows.js), changes nothing in it
    var was = e.state || {};
    popped = was.used || used;
    returning = !!was.used;
    load(window.location.href, false, true).then(function (loaded) {
      popped = null;
      returning = false;
      if (loaded && was.used) window.scrollTo(0, was.scroll);
    });
  });
  /* A table folded to its heading opens when a link goes to it, and so does a long one's row past "Show all". */
  function unfold(el) {
    var fold = el && el.closest('details.folded');
    if (fold) fold.open = true;
    var row = el && el.closest('tr.over-cap'), table = row && row.closest('table');
    if (!table || !table.cap) return;
    table.cap.shown = Infinity;
    showCap(table);
    el.scrollIntoView();
  }
  main.addEventListener('click', function (e) {
    var a = e.target.closest && e.target.closest('a[href^="#"]');
    if (a && a.hash.length > 1) unfold(document.getElementById(a.hash.slice(1)));
  });
  if (window.location.hash.length > 1) unfold(document.getElementById(window.location.hash.slice(1)));
  loadPage = function (href, card, what) { return load(href, false, true, card, what); };
  // A link to a row group further down than the first rows: load them all, then go to it.
  var wanted = window.location.hash.slice(1), cut = main.querySelector('table[data-rest]');
  if (wanted && cut && !document.getElementById(wanted)) {
    load(rowsOf(''), false, false).then(function () {
      var el = document.getElementById(wanted);
      if (el) el.scrollIntoView();
    });
  }
})();
