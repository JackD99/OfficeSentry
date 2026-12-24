/* Client portal settings: how many of each group are shown, and which differ from what this choice replaces, kept
   in step with the boxes. "Show only what differs" leaves those alone on the page, whichever group they're in. */
(function () {
  var form = document.getElementById('portal-form');
  if (!form) return;
  var only = document.getElementById('portal-exceptions');

  function everything(box) {  // "All, including future additions" shows a report whatever its own box says, but
    // not one that has to be selected by name
    if ('byName' in box.dataset) return false;
    var set = box.closest('[data-portal-mode]');
    return !!set && set.querySelector('input[type=radio][value=all]').checked;
  }
  function shown(box) {
    var set = box.closest('[data-portal-mode]');
    if ('byName' in box.dataset && set.querySelector('input[type=radio][value=all]').checked) return false;
    return box.checked || everything(box);
  }
  function differs(box) { return shown(box) !== (box.dataset.usual === '1'); }

  function update() {
    var odd = 0, pressed = only.getAttribute('aria-pressed') === 'true';
    form.querySelectorAll('[data-portal-set]').forEach(function (set) {
      var boxes = set.querySelectorAll('input[data-usual]'), seen = 0, here = 0;
      boxes.forEach(function (box) {
        var label = box.closest('label'), d = differs(box), all = everything(box);
        if (shown(box)) seen++;
        if (d) here++;
        label.querySelector('.differs').hidden = !d;
        label.classList.toggle('shown-by-all', all);
        label.hidden = pressed && !d;
      });
      set.querySelector('[data-count]').textContent = seen + ' of ' + boxes.length + ' shown';
      if (set.tagName === 'DETAILS') set.hidden = pressed && !here;
      if (pressed && here && set.tagName === 'DETAILS') set.open = true;
      odd += here;
    });
    only.querySelector('.count-badge').textContent = odd;
    only.hidden = !odd && !pressed;
  }
  only.addEventListener('click', function () {
    only.setAttribute('aria-pressed', String(only.getAttribute('aria-pressed') !== 'true'));
    update();
  });
  form.addEventListener('change', update);
  form.addEventListener('restored', update);
  update();
})();
