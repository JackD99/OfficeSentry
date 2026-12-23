/* The Reports page's jobs ("Offboarding check", "Insurance renewal"): two lines of them on a laptop and only the open
 * one on a phone, then a button that shows them all. The order never changes, so one person can talk another through
 * it. Without this script every job shows. No dependencies. */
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
    more.querySelector('span').textContent = open ? 'Fewer tasks' : 'All tasks';
  }
  more.addEventListener('click', function () { open = !open; fold(); });
  var timer;
  window.addEventListener('resize', function () { clearTimeout(timer); timer = setTimeout(fold, 100); });
  fold();
  if (document.fonts && document.fonts.ready) document.fonts.ready.then(fold);
})();
