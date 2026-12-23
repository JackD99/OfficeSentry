/* Your place on a page: the client chosen in a comparison, the column a table is sorted by, what's typed in its search
 * and the link followed from it. They live on the page and not in its address, so without this they'd go when you open
 * a client and come Back, reload, or switch between Compact and Modern.
 * Kept in this tab only: in the page's own entry in the browser's history (history.state.place), and across a switch
 * of layout, which is a new entry for the same page, in sessionStorage. */
(function () {
  var SWITCH = 'layout-switch';
  var main = document.querySelector('main');
  if (!main || !history.replaceState) return;

  function here() { return location.pathname + location.search; }
  function kept() { return (history.state && history.state.place) || {}; }
  function keep(name, value) {
    var state = Object.assign({}, history.state), place = Object.assign({}, state.place);
    place[name] = value;
    state.place = place;
    history.replaceState(state, '');
  }
  function heading(th) { return th.querySelector('button.sort').textContent.trim(); }

  main.addEventListener('inspect', function (e) { keep('inspect', e.detail); });
  main.addEventListener('input', function (e) {
    if (e.target.matches('input[data-filter]')) keep('search', e.target.value);
  });
  main.addEventListener('click', function (e) {
    var sort = e.target.closest('table.sortable button.sort');
    if (sort) {
      var th = sort.closest('th');
      keep('sort', { table: sort.closest('table').id, by: heading(th), way: th.getAttribute('aria-sort') });
      return;
    }
    var link = e.target.closest('a[href]');
    if (link && !link.hash && link.origin === location.origin) keep('link', link.getAttribute('href'));
  });
  document.addEventListener('submit', function (e) {
    if (!e.target.matches('.demo-design form')) return;
    try { sessionStorage.setItem(SWITCH, JSON.stringify({ page: here(), place: kept() })); } catch (err) { /* starts afresh */ }
  });

  function resort(sort) {
    // The two layouts draw different tables, so the column is found by its heading.
    var tables = Array.prototype.slice.call(main.querySelectorAll('table.sortable'));
    var own = document.getElementById(sort.table);
    if (own) tables = [own];
    tables.some(function (table) {
      return Array.prototype.some.call(table.querySelectorAll('thead th'), function (th) {
        if (!th.querySelector('button.sort') || heading(th) !== sort.by) return false;
        for (var i = 0; i < 2 && th.getAttribute('aria-sort') !== sort.way; i++) th.querySelector('button.sort').click();
        return true;
      });
    });
  }

  function back() {
    var switched = null;
    try {
      switched = JSON.parse(sessionStorage.getItem(SWITCH) || 'null');
      sessionStorage.removeItem(SWITCH);
    } catch (e) { /* nothing kept */ }
    if (switched && switched.page !== here()) switched = null;
    var place = switched ? switched.place : kept();
    if (place.search) {
      var box = main.querySelector('input[data-filter]');
      if (box) { box.value = place.search; box.dispatchEvent(new Event('input', { bubbles: true })); }
    }
    if (place.sort) resort(place.sort);
    if (place.inspect !== undefined && window.officeSentryInspect) window.officeSentryInspect(place.inspect);
    if (switched) {
      ['inspect', 'sort', 'search'].forEach(function (name) { if (place[name] !== undefined) keep(name, place[name]); });
      // Where the keyboard was: on a phone the choice is inside the folded notice, so that opens again.
      var brief = document.querySelector('.demo-brief');
      if (brief && brief.getClientRects().length) brief.open = true;
      var chosen = Array.prototype.filter.call(document.querySelectorAll('.demo-design [aria-current]'), function (b) {
        return b.getClientRects().length;
      })[0];
      if (chosen) chosen.focus({ preventScroll: true });
    } else if (place.link && !location.hash) {
      var followed = Array.prototype.filter.call(main.querySelectorAll('a[href]'), function (a) {
        return a.getAttribute('href') === place.link && a.getClientRects().length;
      })[0];
      if (followed) followed.focus({ preventScroll: true });
    }
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', back);
  else back();
})();
