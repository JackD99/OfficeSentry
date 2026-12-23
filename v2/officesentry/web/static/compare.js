/* Compare and inspect: pick a row, show that item's details. No new data is fetched.
 * Beside the table (a wide window, a short list) one row is always chosen. Everywhere else the details open
 * under the row that was picked, so they appear where the person is looking, and picking it again closes them.
 * Selection is interface state only. It clears when a filter hides the selected row. */
(function () {
  if (window.officeSentryCompare) {
    window.officeSentryCompare();
    return;
  }
  var wide = window.matchMedia('(min-width: 1280px)');
  var LONG = 6;
  document.documentElement.classList.add('js-compare');

  function rowsOf(root) {
    return Array.prototype.slice.call(root.querySelectorAll('[data-inspect]'));
  }

  function visible(row) {
    // Clearing a search restores the table's "Show all" limit.
    return !row.hidden && !row.matches('table.capped tr.over-cap');
  }

  function firstVisible(root) {
    var rows = rowsOf(root);
    for (var i = 0; i < rows.length; i++) {
      if (visible(rows[i])) return rows[i].getAttribute('data-inspect');
    }
    return null;
  }

  function stackOf(root) {
    return root.querySelector('[data-compare-inline]') || root.querySelector('.compare-main');
  }

  function clearSlots(root) {
    var stack = stackOf(root);
    root.querySelectorAll('.inspect-inline').forEach(function (panel) {
      if (stack && panel.parentNode !== stack) stack.appendChild(panel);
    });
    root.querySelectorAll('.inspect-slot').forEach(function (slot) {
      if (slot.parentNode) slot.parentNode.removeChild(slot);
    });
  }

  function place(root, id) {
    clearSlots(root);
    if (!root.classList.contains('is-with-row')) return;
    var row = root.querySelector('[data-inspect="' + id + '"]');
    var panel = root.querySelector('.inspect-inline[data-panel="' + id + '"]');
    if (!row || !panel) return;
    var slot;
    if (row.tagName === 'TR') {
      slot = document.createElement('tr');
      slot.className = 'inspect-slot';
      var cell = document.createElement('td');
      cell.colSpan = Array.prototype.reduce.call(row.cells, function (n, c) { return n + c.colSpan; }, 0);
      cell.appendChild(panel);
      slot.appendChild(cell);
    } else {
      slot = document.createElement(row.parentNode && row.parentNode.tagName === 'UL' ? 'li' : 'div');
      slot.className = 'inspect-slot';
      slot.appendChild(panel);
    }
    var after = row.nextElementSibling;
    if (after && after.classList.contains('row-note')) after = after.nextElementSibling;
    row.parentNode.insertBefore(slot, after);
  }

  /* Whether the comparison has turned into a card per row (table.cards in layouts.css). */
  function isCards(root) {
    var head = root.querySelector('.compare-table.cards > thead');
    return !!head && getComputedStyle(head).display === 'none';
  }

  function layout(root) {
    var side = root.querySelector('.inspect-side');
    var selected = root.querySelector('[data-inspect].is-selected');
    var long = rowsOf(root).filter(function (row) { return !row.hidden; }).length > LONG;
    var beside = wide.matches && !long;
    root.classList.toggle('is-beside', beside);
    // A table that keeps its rows only on the full width has it: its details open under the row instead.
    if (beside && isCards(root)) {
      beside = false;
      root.classList.remove('is-beside');
    }
    root.classList.toggle('is-with-row', !beside);
    // Pinned while the page scrolls only when all of it can be seen; taller, it scrolls with the page.
    if (side) {
      var panel = side.querySelector('[data-panel]:not([hidden])');
      side.classList.toggle('is-pinned', beside && !!panel && panel.offsetHeight + 80 < window.innerHeight);
    }
    if (selected && !selected.hidden) place(root, selected.getAttribute('data-inspect'));
    else clearSlots(root);
    return beside;
  }

  function showDemoReview(root, id) {
    if (!root.querySelector('#compare-table')) return;
    document.querySelectorAll('[data-demo-review]').forEach(function (link) {
      link.hidden = link.getAttribute('data-demo-review') !== id;
    });
  }

  function clear(root) {
    showDemoReview(root, firstVisible(root));
    rowsOf(root).forEach(function (row) {
      row.classList.remove('is-selected');
      var pick = row.querySelector('[data-pick]');
      if (pick) pick.setAttribute('aria-pressed', 'false');
    });
    root.querySelectorAll('[data-panel]').forEach(function (panel) {
      panel.hidden = true;
      panel.classList.remove('is-open');
    });
    clearSlots(root);
    layout(root);
  }

  function say(root, id, what) {
    var row = root.querySelector('[data-inspect="' + id + '"]');
    var live = root.querySelector('[data-compare-live]');
    if (live && row) live.textContent = (row.getAttribute('data-name-label') || 'Item') + ' ' + what;
  }

  function show(root, id, focusPanel) {
    if (!id) {
      clear(root);
      return;
    }
    rowsOf(root).forEach(function (row) {
      var on = row.getAttribute('data-inspect') === id;
      row.classList.toggle('is-selected', on);
      var pick = row.querySelector('[data-pick]');
      if (pick) pick.setAttribute('aria-pressed', on ? 'true' : 'false');
    });
    root.querySelectorAll('[data-panel]').forEach(function (panel) {
      var on = panel.getAttribute('data-panel') === id;
      panel.hidden = !on;
      panel.classList.toggle('is-open', on);
    });
    showDemoReview(root, id);
    say(root, id, 'selected');
    layout(root);
    if (focusPanel) {
      var beside = root.classList.contains('is-beside');
      var target = root.querySelector((beside ? '.inspect-side ' : '.inspect-inline') + '[data-panel="' + id + '"]');
      var heading = target && target.querySelector('h2');
      if (heading) heading.focus();
    }
  }

  // Beside the table something is always chosen; under it, nothing until someone picks a row.
  function settle(root) {
    if (root.querySelector('[data-inspect].is-selected')) return;
    if (layout(root) && firstVisible(root)) show(root, firstVisible(root), false);
  }

  function start(root) {
    var hash = (location.hash.match(/^#inspect-(.+)$/) || [])[1];
    if (hash) {
      show(root, hash, false);
      return;
    }
    clear(root);
    settle(root);
  }

  function sync(root) {
    var selected = root.querySelector('[data-inspect].is-selected');
    if (selected && visible(selected)) {
      layout(root);
      return;
    }
    clear(root);
    settle(root);
  }

  function boot() {
    document.querySelectorAll('[data-compare]').forEach(start);
  }

  function syncAll() {
    document.querySelectorAll('[data-compare]').forEach(sync);
  }

  document.addEventListener('click', function (e) {
    var back = e.target.closest && e.target.closest('[data-compare-back]');
    if (back) {
      var root = back.closest('[data-compare]');
      var selected = root && root.querySelector('[data-inspect].is-selected');
      if (selected) {
        e.preventDefault();
        selected.scrollIntoView({ block: 'nearest' });
        var pick = selected.querySelector('[data-pick]') || selected;
        if (pick.focus) pick.focus();
      }
      return;
    }
    var figures = e.target.closest && e.target.closest('[data-all-figures]');
    if (figures) {
      var open = figures.closest('tr').classList.toggle('all');
      figures.setAttribute('aria-expanded', open ? 'true' : 'false');
      return;
    }
    var sort = e.target.closest && e.target.closest('[data-compare] button.sort');
    if (sort) {
      // tables.js has just put the rows in a new order: the open details go back under their row.
      sync(sort.closest('[data-compare]'));
      return;
    }
    var pick = e.target.closest && e.target.closest('[data-pick]');
    if (!pick) return;
    var root = pick.closest('[data-compare]');
    if (!root) return;
    e.preventDefault();
    var was = pick.getBoundingClientRect().top;
    if (!root.classList.contains('is-beside') && pick.getAttribute('aria-pressed') === 'true') {
      clear(root);
      say(root, pick.getAttribute('data-pick'), 'closed');
    } else show(root, pick.getAttribute('data-pick'), false);
    var chosen = root.querySelector('[data-inspect].is-selected');
    root.dispatchEvent(new CustomEvent('inspect', { bubbles: true, detail: chosen ? chosen.getAttribute('data-inspect') : '' }));  // place.js
    // Details closing further up move the page; keep the button under the pointer.
    window.scrollBy(0, pick.getBoundingClientRect().top - was);
  });

  // Reflow the current selection across the breakpoint. Only a new page needs boot().
  window.addEventListener('resize', function () {
    document.querySelectorAll('[data-compare]').forEach(function (root) {
      layout(root);
      settle(root);
    });
  });

  // The panel was measured in a stand-in font if the page's own had not arrived.
  if (document.fonts && document.fonts.ready) {
    document.fonts.ready.then(function () { document.querySelectorAll('[data-compare]').forEach(layout); });
  }

  /* Back on a page left with this row chosen (place.js), or with none: '' closes the details where they can be. */
  window.officeSentryInspect = function (id) {
    document.querySelectorAll('[data-compare]').forEach(function (root) {
      var row = id && root.querySelector('[data-inspect="' + id + '"]');
      if (row && visible(row)) show(root, id, false);
    });
  };
  window.officeSentryCompare = boot;
  window.officeSentryCompareSync = syncAll;
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
  else boot();
})();
