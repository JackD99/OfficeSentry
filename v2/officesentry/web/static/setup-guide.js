/* The setup walkthrough (_setup_guide.html): opens the whole of it on a home page, and on the pages where a step is done
 * shows the small one and rings what to press. Escape puts it away, as its own button does. */
(function () {
  var guide = document.getElementById('setup-guide');
  if (guide && guide.showModal) {
    var later = guide.querySelector('[data-guide-later]');
    var show = function (name) {
      guide.querySelectorAll('[data-guide-panel]').forEach(function (p) { p.hidden = p.dataset.guidePanel !== name; });
      guide.querySelector('[data-guide-panel="' + name + '"] h2').focus();
    };
    guide.addEventListener('click', function (e) {
      var button = e.target.closest('[data-guide-show]');
      if (button) show(button.dataset.guideShow);
    });
    guide.addEventListener('cancel', function (e) {
      e.preventDefault();
      later.requestSubmit();
    });
    guide.showModal();
    var open = guide.querySelector('[data-guide-panel]:not([hidden]) h2');
    if (open) open.focus();
  }

  var hint = document.getElementById('setup-hint');
  if (!hint) return;
  hint.hidden = false;
  document.body.classList.add('has-guide-hint');
  var point = null;
  hint.dataset.points.split('|').some(function (where) {
    point = where && document.querySelector('main ' + where);
    return point;
  });
  if (!point) return;
  point.classList.add('guide-ring');
  var box = point.getBoundingClientRect();
  if (box.top < 0 || box.bottom > window.innerHeight - hint.offsetHeight) point.scrollIntoView({block: 'center'});
})();
