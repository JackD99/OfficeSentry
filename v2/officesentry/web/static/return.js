/* The way back from a report to where it was opened. No dependencies.
 * In a [data-return="Supplier questionnaire"] page, following a link from an item with an id (a control, a
 * question) remembers the item, the link and how far down the window the item was. The page it opens then shows
 * "Back to Supplier questionnaire" above it (#return-bar in base.html), and coming back, by that link or the
 * browser's Back button, puts the item where it was with the keyboard on the link that was followed.
 * Kept in this tab only (sessionStorage) and only for the page the link opened, so the bar never shows on a
 * page someone reached another way. Without storage or this script, the browser's Back button still works. */
(function () {
  var KEY = 'return', LABEL = 'return-label';  // where the trip started, and that page's name
  function read() {
    try { return JSON.parse(sessionStorage.getItem(KEY) || 'null'); } catch (e) { return null; }
  }
  function write(trip) {
    try { if (trip) sessionStorage.setItem(KEY, JSON.stringify(trip)); else sessionStorage.removeItem(KEY); } catch (e) { /* not kept */ }
  }
  function label(text) {
    try {
      if (text === undefined) return sessionStorage.getItem(LABEL) || '';
      sessionStorage.setItem(LABEL, text);
    } catch (e) { /* not kept */ }
    return '';
  }
  function links(item) { return Array.prototype.slice.call(item.querySelectorAll('a[href]')); }

  document.addEventListener('click', function (e) {
    var a = e.target.closest && e.target.closest('a[href]');
    var page = a && a.closest('[data-return]');
    if (!page || e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || a.target) return;
    var item = a.closest('[id]'), url = new URL(a.href, window.location.href);
    if (!item || item === page || url.origin !== window.location.origin || url.pathname === window.location.pathname) return;
    write({
      to: url.pathname,
      from: window.location.pathname,
      search: window.location.search,
      item: item.id,
      link: links(item).indexOf(a),
      top: item.getBoundingClientRect().top
    });
    label(page.getAttribute('data-return'));
  });

  function arrive() {
    var trip = read(), bar = document.getElementById('return-bar');
    var here = window.location.pathname;
    if (bar) bar.hidden = true;
    if (!trip) return;
    if (here === trip.to) {
      if (!bar) return;
      var back = bar.querySelector('a');
      var url = new URL(window.location.href);  // set in parts, so it's always a page of this site
      url.pathname = trip.from;
      url.search = trip.search;
      url.hash = trip.item;
      back.href = url.href;
      back.querySelector('span').textContent = 'Back to ' + label();
      bar.hidden = false;
      return;
    }
    if (here !== trip.from) return;
    write(null);
    var item = document.getElementById(trip.item);
    if (!item) return;
    var link = links(item)[trip.link];
    if (link) link.focus({ preventScroll: true });
    window.scrollBy(0, item.getBoundingClientRect().top - trip.top);
  }
  // After the page has its fonts and the browser has scrolled to the address's #item, so the place holds. A page
  // the browser kept (Back) comes with pageshow alone.
  window.addEventListener('pageshow', function () {
    if (document.fonts && document.fonts.ready) document.fonts.ready.then(function () { window.requestAnimationFrame(arrive); });
    else arrive();
  });
})();
