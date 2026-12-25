/* Your place on a page: the client chosen in a comparison, the column a table is sorted by, what's typed in its search
 * and the link followed from it. They live on the page and not in its address, so without this they'd go when you open
 * a client and come Back, or reload. Kept in this tab only, in the page's own entry in the browser's history
 * (history.state.place). */
(function () {
  var main = document.querySelector('main');
  if (!main || !history.replaceState) return;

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

  function resort(sort) {
    // The two layouts draw different tables (Back after changing layout), so the column is found by its heading.
    var tables = Array.prototype.slice.call(main.querySelectorAll('table.sortable'));
    var own = document.getElementById(sort.table);
    if (own) tables = [own];
    tables.some(function (table) {
      // Only its first rows are here: every row first, then in order.
      var rows = window.officeSentryEvery && window.officeSentryEvery(table);
      if (rows) { rows.then(function (loaded) { if (loaded) resort(sort); }); return true; }
      return Array.prototype.some.call(table.querySelectorAll('thead th'), function (th) {
        if (!th.querySelector('button.sort') || heading(th) !== sort.by) return false;
        for (var i = 0; i < 2 && th.getAttribute('aria-sort') !== sort.way; i++) th.querySelector('button.sort').click();
        return true;
      });
    });
  }

  function back() {
    var place = kept();
    if (place.search) {
      var box = main.querySelector('input[data-filter]');
      if (box) { box.value = place.search; box.dispatchEvent(new Event('input', { bubbles: true })); }
    }
    if (place.sort) resort(place.sort);
    again(place);
    // A search of a long list, or its order, comes back with other rows: the place is found again among those.
    if (main.querySelector('table[data-rest], table[data-found]') && (place.search || place.sort)) {
      document.addEventListener('rows-loaded', function () { again(place); }, { once: true });
    }
  }
  function again(place) {
    if (place.inspect !== undefined && window.officeSentryInspect) window.officeSentryInspect(place.inspect);
    if (place.link && !location.hash) {
      var followed = Array.prototype.filter.call(main.querySelectorAll('a[href]'), function (a) {
        return a.getAttribute('href') === place.link && a.getClientRects().length;
      })[0];
      if (followed) followed.focus({ preventScroll: true });
    }
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', back);
  else back();
})();
