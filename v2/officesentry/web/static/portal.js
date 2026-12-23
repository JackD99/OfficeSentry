/* Client portal settings: how many of each group are shown, and which differ from what this choice replaces, kept
   in step with the boxes. "Show only what differs" leaves those alone on the page, whichever group they're in. */
(function () {
  var form = document.getElementById('portal-form');
  if (!form) return;
  var only = document.getElementById('portal-exceptions');

  function everything(box) {  // "All, including future additions" shows a report whatever its own box says
    var set = box.closest('[data-portal-mode]');
    return !!set && set.querySelector('input[type=radio][value=all]').checked;
  }
  function differs(box) { return (box.checked || everything(box)) !== (box.dataset.usual === '1'); }

  function update() {
    var odd = 0, pressed = only.getAttribute('aria-pressed') === 'true';
    form.querySelectorAll('[data-portal-set]').forEach(function (set) {
      var boxes = set.querySelectorAll('input[data-usual]'), shown = 0, here = 0;
      boxes.forEach(function (box) {
        var label = box.closest('label'), d = differs(box), all = everything(box);
        if (box.checked || all) shown++;
        if (d) here++;
        label.querySelector('.differs').hidden = !d;
        label.classList.toggle('shown-by-all', all);
        label.hidden = pressed && !d;
      });
      set.querySelector('[data-count]').textContent = shown + ' of ' + boxes.length + ' shown';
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
