/* One person's work (my_work_person.html): "Tick all" ticks every job that can be handed on, or unticks them. */
(function () {
  'use strict';
  var button = document.querySelector('[data-tick-all]');
  if (!button) { return; }
  var boxes = Array.prototype.slice.call(document.querySelectorAll('input[name="job"]'));
  function all() { return boxes.every(function (b) { return b.checked; }); }
  function say() { button.textContent = all() ? 'Untick all' : 'Tick all'; }
  button.hidden = false;
  button.addEventListener('click', function () {
    var on = !all();
    boxes.forEach(function (b) { b.checked = on; });
    say();
  });
  document.addEventListener('change', function (e) { if (e.target.name === 'job') { say(); } });
  say();
})();
