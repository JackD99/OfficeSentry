/* The Reports page's questions ("Who can access client data?"): two lines of them on a laptop and only the open
 * one on a phone, then a button that shows them all. The order never changes, so one person can talk another through
 * it. Without this script every question shows. And the areas under
 * them: each folds to its heading on a phone, and opens for a search or a link to it. No dependencies. */
(function () {
  var nav = document.getElementById('uses'), more = nav && nav.querySelector('.uses-more');
  if (!more) return;
  var LINES = 2;
  var links = Array.prototype.slice.call(nav.querySelectorAll('a'));
  var phone = window.matchMedia('(max-width: 640px)');
  var open = false;

  function lines() {
    var tops = [];
    links.concat(more).forEach(function (el) {
      if (!el.hidden && tops.indexOf(el.offsetTop) === -1) tops.push(el.offsetTop);
    });
    return tops.length;
  }
  function fold() {
    links.forEach(function (a) { a.hidden = false; });
    more.hidden = true;
    if (open) {
      more.hidden = false;
    } else if (phone.matches) {
      links.forEach(function (a) { a.hidden = !a.classList.contains('active'); });
      more.hidden = false;
    } else if (lines() > LINES) {
      more.hidden = false;
      for (var i = links.length - 1; i > 0 && lines() > LINES; i--) {
        if (!links[i].classList.contains('active')) links[i].hidden = true;
      }
    }
    more.setAttribute('aria-expanded', String(open));
    more.querySelector('span').textContent = open ? 'Fewer questions' : 'All questions';
  }
  more.addEventListener('click', function () { open = !open; fold(); });
  var timer;
  window.addEventListener('resize', function () { clearTimeout(timer); timer = setTimeout(fold, 100); });
  fold();
  if (document.fonts && document.fonts.ready) document.fonts.ready.then(fold);
})();

(function () {
  var library = document.getElementById('library'), box = document.querySelector('[data-report-search="library"]');
  if (!library) return;
  var folds = Array.prototype.slice.call(library.querySelectorAll('details'));
  var areas = folds.filter(function (d) { return d.classList.contains('lib-area'); });
  if (window.matchMedia('(max-width: 640px)').matches && areas.length > 2) {
    areas.forEach(function (d) { d.open = '#' + d.id === window.location.hash; });
  }
  var before = null;  // which were open when the search began, put back when it's cleared
  function search() {
    var on = !!(box && box.value.trim());
    library.classList.toggle('searching', on);
    if (on && !before) before = folds.map(function (d) { return d.open; });
    if (on) folds.forEach(function (d) { d.open = true; });
    else if (before) { folds.forEach(function (d, i) { d.open = before[i]; }); before = null; }
  }
  if (box) box.addEventListener('input', search);
  search();
  library.addEventListener('click', function (e) {
    var a = e.target.closest('.lib-jump a'), area = a && document.getElementById(a.hash.slice(1));
    if (area) area.open = true;
  });
})();
