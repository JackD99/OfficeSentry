/* The graph open on a report's page (_graph.html). Each day it moved is a link in the list under it; a click on that
 * part of the graph is a click on the link. Without this script the links and buttons do the same. */
(function () {
  var main = document.querySelector('main');
  if (!main) return;
  main.addEventListener('click', function (e) {
    var hit = e.target.closest && e.target.closest('svg.chart [data-step]');
    if (!hit || e.button !== 0) return;
    var link = main.querySelector('a[data-step="' + hit.getAttribute('data-step') + '"]');
    if (link && link.getAttribute('aria-current') !== 'true') link.click();
  });
})();
