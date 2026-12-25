/* The Reviews list (reporting_queue.html): tick every client with nothing new since its last report, and say on the
 * button how many are ticked, since a long list shows only its first rows. */
(function () {
  var bar = document.getElementById('bulk-actions');
  if (!bar) return;
  var tick = bar.querySelector('[data-tick-same]');
  var count = bar.querySelector('[data-ticked]');
  var boxes = Array.prototype.slice.call(document.querySelectorAll('input[name=tenants][form=bulk]'));

  function update() {
    var n = boxes.filter(function (b) { return b.checked; }).length;
    count.textContent = n ? ' (' + n + ')' : '';
  }

  document.addEventListener('change', function (e) { if (boxes.indexOf(e.target) !== -1) update(); });
  if (tick) {
    tick.hidden = false;
    tick.addEventListener('click', function () {
      boxes.forEach(function (b) { if (b.hasAttribute('data-same')) b.checked = true; });
      update();
    });
  }
  window.addEventListener('pageshow', update);  // a browser can put the ticks back by itself
  update();
})();
