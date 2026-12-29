/* The monthly review (reports/monthly_review.html): a link to anything in the detail opens the part it's in. On a phone
 * each check inside a part starts closed too, so the part is a list to pick from. */
(function () {
  var folds = document.querySelectorAll('details.check, details.tidy-item');

  function open(id) {
    for (var el = id && document.getElementById(id); el; el = el.parentElement) {
      if (el.tagName === 'DETAILS') el.open = true;
    }
  }

  if (window.matchMedia('(max-width: 720px)').matches) {
    folds.forEach(function (d) { d.open = false; });
  }
  var asked = location.hash.slice(1);
  if (asked && document.getElementById(asked)) {
    open(asked);
    document.getElementById(asked).scrollIntoView();  // opening it, or closing the rest, moved it
  }
  // Before the browser scrolls to it, so the page stops in the right place.
  document.addEventListener('click', function (e) {
    var a = e.target.closest && e.target.closest('a[href^="#"]');
    if (a) open(a.getAttribute('href').slice(1));
  });
  window.addEventListener('hashchange', function () { open(location.hash.slice(1)); });
  window.addEventListener('beforeprint', function () {
    document.querySelectorAll('details.part, details.check, details.tidy-item').forEach(function (d) { d.open = true; });
  });
})();
