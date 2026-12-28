/* A report shows one of its tables at a time (.table-set in data_report.html): the one its address names after the #,
 * else the one the page starts on. The row of choices above the rows is links, and each table has it above its own rows
 * with its own choice marked, so this only shows one and puts the others away. Without script they're all there. */
(function () {
  var showing = '', opened = '';  // the table on show, and the one the page opened on

  function panels() { return Array.prototype.slice.call(document.querySelectorAll('.table-set > .table-panel')); }

  function named(hash) {
    var id = decodeURIComponent((hash || '').replace(/^#/, ''));
    var el = id && document.getElementById(id);
    return el && el.closest('.table-panel');
  }

  /* On a phone the choices are one line that moves sideways: the one that's on comes into view. */
  function centre(panel) {
    var on = panel.querySelector('.strip [aria-current]'), strip = on && on.closest('.strip');
    if (strip && strip.scrollWidth > strip.clientWidth) strip.scrollLeft = on.offsetLeft - (strip.clientWidth - on.offsetWidth) / 2;
  }

  function show(panel, focus) {
    if (!panel) return;
    var changed = panel.classList.contains('is-behind');
    panels().forEach(function (p) { p.classList.toggle('is-behind', p !== panel); });
    showing = panel.getAttribute('data-table');
    centre(panel);
    if (changed) window.dispatchEvent(new Event('resize'));  // tables measure themselves once they can be seen
    if (focus) {
      var on = panel.querySelector('.strip [aria-current]');
      if (on) on.focus({ preventScroll: true });
    }
  }

  function start() {
    var all = panels();
    if (!all.length) return;
    // A change to the rows keeps the table it was made on, whatever its address names.
    show(named(location.hash) || all.filter(function (p) { return p.getAttribute('data-table') === showing; })[0] ||
      all.filter(function (p) { return !p.classList.contains('is-behind'); })[0] || all[0], false);
    if (!opened) opened = showing;
  }

  document.addEventListener('click', function (e) {
    var a = e.target.closest && e.target.closest('.strip a[href^="#"]');
    if (!a || e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    var panel = named(a.hash);
    if (!panel) return;
    e.preventDefault();  // the page stays where it is, rather than jumping to the table
    if (a.hash !== location.hash) history.pushState(Object.assign({}, history.state), '', a.hash);
    show(panel, true);
  });
  window.addEventListener('hashchange', function () { show(named(location.hash), false); });
  window.addEventListener('popstate', function () {  // back to the address without a # is back to where it opened
    show(named(location.hash) || panels().filter(function (p) { return p.getAttribute('data-table') === opened; })[0], false);
  });
  /* The chart and the rows' notes, on or off for every report until changed (data_report.html sets them before the page draws). */
  var root = document.documentElement;
  function marks() {
    document.querySelectorAll('[data-shows]').forEach(function (b) {
      b.setAttribute('aria-pressed', String(root.classList.contains('shows-' + b.getAttribute('data-shows'))));
    });
  }
  document.addEventListener('click', function (e) {
    var b = e.target.closest && e.target.closest('[data-shows]');
    if (!b) return;
    var what = b.getAttribute('data-shows'), on = root.classList.toggle('shows-' + what);
    try { localStorage.setItem('report-' + what, on ? 'on' : 'off'); } catch (err) { /* until the page is left */ }
    marks();
    window.dispatchEvent(new Event('resize'));
  });

  document.addEventListener('rows-loaded', function () { start(); marks(); });
  start();
  marks();
})();
