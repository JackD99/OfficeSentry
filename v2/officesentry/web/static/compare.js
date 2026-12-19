/* Compare and inspect: pick a row, show that item's details. No new data is fetched.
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

  function firstVisible(root) {
    var rows = rowsOf(root);
    for (var i = 0; i < rows.length; i++) {
      if (!rows[i].hidden) return rows[i].getAttribute('data-inspect');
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
      cell.colSpan = row.cells.length;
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

  function panelHeight(root, id) {
    var panel = (id && root.querySelector('.inspect-side [data-panel="' + id + '"]'))
      || root.querySelector('.inspect-side [data-panel]:not([hidden])')
      || root.querySelector('.inspect-inline.is-open');
    if (!panel) return 0;
    var side = root.querySelector('.inspect-side');
    var hidden = panel.hidden;
    var sideWasNone = side && getComputedStyle(side).display === 'none';
    panel.hidden = false;
    if (side && sideWasNone) {
      side.style.display = 'block';
      side.style.position = 'absolute';
      side.style.visibility = 'hidden';
      side.style.width = '340px';
    }
    var height = panel.offsetHeight;
    panel.hidden = hidden;
    if (side && sideWasNone) {
      side.style.display = '';
      side.style.position = '';
      side.style.visibility = '';
      side.style.width = '';
    }
    return height;
  }

  function layout(root) {
    var side = root.querySelector('.inspect-side');
    var selected = root.querySelector('[data-inspect].is-selected');
    var id = selected && selected.getAttribute('data-inspect');
    var long = rowsOf(root).filter(function (row) { return !row.hidden; }).length > LONG;
    var fits = panelHeight(root, id) + 80 < window.innerHeight;
    var beside = wide.matches && fits && !long;
    root.classList.toggle('is-beside', beside);
    root.classList.toggle('is-with-row', long);
    if (side) side.classList.toggle('is-pinned', beside);
    if (selected && !selected.hidden) place(root, selected.getAttribute('data-inspect'));
    else clearSlots(root);
  }

  function clear(root) {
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
    var name = root.querySelector('[data-inspect="' + id + '"]');
    var live = root.querySelector('[data-compare-live]');
    if (live && name) live.textContent = (name.getAttribute('data-name-label') || 'Item') + ' selected';
    layout(root);
    if (focusPanel) {
      var beside = root.classList.contains('is-beside');
      var target = root.querySelector((beside ? '.inspect-side ' : '.inspect-inline') + '[data-panel="' + id + '"]');
      var heading = target && target.querySelector('h2');
      if (heading) heading.focus();
    }
  }

  function start(root) {
    var hash = (location.hash.match(/^#inspect-(.+)$/) || [])[1];
    var startId = hash || firstVisible(root);
    if (startId) show(root, startId, false);
    else clear(root);
  }

  function sync(root) {
    var selected = root.querySelector('[data-inspect].is-selected');
    if (!selected || selected.hidden) {
      var next = firstVisible(root);
      if (next) show(root, next, false);
      else clear(root);
    } else {
      layout(root);
    }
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
    var pick = e.target.closest && e.target.closest('[data-pick]');
    if (!pick) return;
    var root = pick.closest('[data-compare]');
    if (!root) return;
    e.preventDefault();
    show(root, pick.getAttribute('data-pick'), false);
  });

  document.addEventListener('input', function (e) {
    var filter = e.target;
    if (!filter || !filter.matches || !filter.matches('[data-compare-filter], [data-filter]')) return;
    var root = filter.closest('[data-compare]');
    if (!root) return;
    if (filter.hasAttribute('data-compare-filter')) {
      var q = filter.value.trim().toLowerCase();
      rowsOf(root).forEach(function (row) {
        row.hidden = !!(q && (row.getAttribute('data-name') || '').indexOf(q) === -1);
      });
    }
    sync(root);
  });

  wide.addEventListener('change', boot);
  window.addEventListener('resize', function () {
    document.querySelectorAll('[data-compare]').forEach(layout);
  });

  window.officeSentryCompare = boot;
  window.officeSentryCompareSync = syncAll;
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
  else boot();
})();
