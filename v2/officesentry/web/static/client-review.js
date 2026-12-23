/* The monthly review on a phone (reports/monthly_review.html): each check in the detail starts closed, so the page is
 * a list to pick from, and a link to one opens it. On a laptop, and without script, they all start open. */
(function () {
  var folds = document.querySelectorAll('details.check, details.tidy-item');
  if (!folds.length) return;

  function open(id) {
    var el = id && document.getElementById(id);
    if (el && el.tagName === 'DETAILS') el.open = true;
  }

  if (window.matchMedia('(max-width: 720px)').matches) {
    folds.forEach(function (d) { d.open = false; });
    var asked = location.hash.slice(1);
    open(asked);
    // Closing the rest moved the one the address asks for.
    if (asked && document.getElementById(asked)) document.getElementById(asked).scrollIntoView();
  }
  // Before the browser scrolls to it, so the page stops in the right place.
  document.addEventListener('click', function (e) {
    var a = e.target.closest && e.target.closest('a[href^="#"]');
    if (a) open(a.getAttribute('href').slice(1));
  });
  window.addEventListener('hashchange', function () { open(location.hash.slice(1)); });
  window.addEventListener('beforeprint', function () { folds.forEach(function (d) { d.open = true; }); });
})();
