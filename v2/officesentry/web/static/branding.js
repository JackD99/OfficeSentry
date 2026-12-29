/* Branding: the made-up review and email beside the form follow what's typed, before anything is saved. */
(function () {
  var card = document.getElementById('preview'), form = document.getElementById('brand-form');
  if (!card || !form) return;
  var pick = document.getElementById('preview-pick'), usual = form.dataset.usualName;

  function show() {
    var chosen = pick.querySelector('input:checked').value;
    card.querySelectorAll('[data-preview]').forEach(function (el) { el.toggleAttribute('hidden', el.dataset.preview !== chosen); });
  }
  pick.hidden = false;
  pick.addEventListener('change', show);
  show();

  /* White or near-black, whichever reads better on the colour (reports/branding.py, on_accent). */
  function light(hex) {
    return [1, 3, 5].map(function (i) {
      var c = parseInt(hex.substr(i, 2), 16) / 255;
      return c <= 0.03928 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4);
    }).reduce(function (sum, c, i) { return sum + c * [0.2126, 0.7152, 0.0722][i]; }, 0);
  }
  function short(text, n) { return text.length > n ? text.slice(0, n - 1) + '…' : text; }
  function draw() {
    var accent = form.elements.accent.value, l = light(accent);
    var on = 1.05 / (l + 0.05) >= (l + 0.05) / (light('#111827') + 0.05) ? '#ffffff' : '#111827';
    var name = form.elements.name.value.trim() || usual, contact = form.elements.contact.value.trim();
    var words = {
      name: short(name, 40),
      contact: short(contact || 'Your contact line', 66),
      footer: short(form.elements.report_footer.value.trim() || 'Your footer note, on the last page', 76),
      signed: short(contact ? name + ' · ' + contact : name, 76)
    };
    card.querySelectorAll('[data-brand]').forEach(function (el) { el.setAttribute('fill', el.dataset.brand === 'accent' ? accent : on); });
    card.querySelectorAll('[data-brand-line]').forEach(function (el) { el.parentNode.setAttribute('stroke', on); });
    card.querySelectorAll('[data-brand-text]').forEach(function (el) { el.textContent = words[el.dataset.brandText]; });
  }
  form.addEventListener('input', draw);
  form.addEventListener('restored', draw);
  draw();
})();
