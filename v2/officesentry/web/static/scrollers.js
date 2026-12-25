/* Wide tables and charts: a box that scrolls sideways can be focused, so keyboard users can scroll it too (WCAG
 * 2.1.1). For the portal's pages (base.html) and a client report shown as a page (reports/_layout.html). */
(function () {
  function focusable() {
    document.querySelectorAll('.scroll-x, .table-scroll, .chart-scroll, .table-wrap').forEach(function (box) {
      if (box.scrollWidth > box.clientWidth + 1) {
        if (!box.hasAttribute('tabindex')) box.setAttribute('tabindex', '0');
        if (!box.hasAttribute('role')) box.setAttribute('role', 'region');
        if (!box.hasAttribute('aria-label')) {
          var card = box.closest('section, .card');
          var heading = card && card.querySelector('h1, h2, h3');
          box.setAttribute('aria-label', heading ? heading.textContent.trim() + ' (scrolls sideways)' : 'More to the side (scrolls sideways)');
        }
      }
    });
  }
  var timer;
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', focusable);
  else focusable();
  window.addEventListener('resize', function () { clearTimeout(timer); timer = setTimeout(focusable, 150); });
})();
