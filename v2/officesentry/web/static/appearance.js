/* Appearance on My account: a small preview of the layout, row height, light or dark and colour being chosen, and what's changed
 * but not saved, with Cancel to put it back. The rest of the page keeps the saved look until Save. No dependencies.
 *
 * The preview has its own colours: tokens.css and themes.css set them on the page's root, so the rules for the look
 * being previewed are read from those stylesheets and their colours set on the preview alone. */
(function () {
  var section = document.getElementById('appearance');
  var form = section && section.querySelector('form');
  if (!form) return;
  var preview = document.getElementById('look-preview');
  var cancel = document.getElementById('appearance-cancel'), state = document.getElementById('appearance-state');
  var device = window.matchMedia('(prefers-color-scheme: dark)');
  var saved = look();

  function picked(name) { return form.querySelector('input[name="' + name + '"]:checked'); }
  function look() {
    return ['design', 'rows', 'theme', 'accent'].map(picked).filter(Boolean).map(function (el) { return el.getAttribute('data-label'); }).join(', ');
  }
  /* The colours (--name: value) of the top-level rules with one of these selectors, the later selector winning. */
  function colours(selectors) {
    var found = {};
    selectors.forEach(function (wanted) {
      Array.prototype.forEach.call(document.styleSheets, function (sheet) {
        var rules;
        try { rules = sheet.cssRules; } catch (e) { return; }
        Array.prototype.forEach.call(rules, function (rule) {
          if (!rule.selectorText || rule.selectorText.split(',').map(function (s) { return s.trim(); }).indexOf(wanted) === -1) return;
          Array.prototype.forEach.call(rule.style, function (name) {
            if (name.indexOf('--') === 0) found[name] = rule.style.getPropertyValue(name);
          });
        });
      });
    });
    return found;
  }
  function draw() {
    if (!preview) return;
    var dark = picked('theme').value === 'dark' || (picked('theme').value === 'system' && device.matches);
    var accent = '[data-accent="' + picked('accent').value + '"]';
    var chosen = colours(dark ? [':root', ':root[data-theme="dark"]', ':root[data-theme="dark"]' + accent] : [':root', accent]);
    Object.keys(chosen).forEach(function (name) { preview.style.setProperty(name, chosen[name]); });
    preview.setAttribute('data-layout', picked('design').value);
    preview.setAttribute('data-rows', picked('rows').value);
    preview.setAttribute('aria-label', 'Preview: ' + look());
    preview.hidden = false;
  }
  function changed() {
    var pending = look() !== saved;
    cancel.hidden = !pending;
    state.textContent = pending ? 'Not saved yet: ' + look() + '.' : '';
    draw();
  }
  form.addEventListener('change', changed);
  form.addEventListener('reset', function () {
    window.setTimeout(function () {  // once the form has put its choices back
      changed();
      (picked('design') || picked('theme')).focus();
    });
  });
  device.addEventListener('change', draw);
  draw();
  // Saved: the page opens at this section (#appearance), and the keyboard starts here too, once the browser has been to it.
  if (section.hasAttribute('data-saved')) window.addEventListener('pageshow', function () {
    window.setTimeout(function () { document.getElementById('appearance-h').focus({ preventScroll: true }); });
  });
})();
