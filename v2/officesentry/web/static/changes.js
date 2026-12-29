/* Every settings form saves the same way (form[data-changes], or every form in [data-changes-forms]). Nothing shows
   until something is edited: then its own Save button follows the window as a bar that says how much has changed, with
   Undo beside it, and the browser asks before the page is left. A form the server refused keeps what was typed
   (passwords, files and web addresses aside). On Data retention each period also says the date it keeps back to. */
(function () {
  var forms = document.querySelectorAll('form[data-changes], [data-changes-forms] form');
  if (!forms.length) return;
  var unsaved = new Set(), again = [], leaving = false;  // the forms with something not saved yet, and whether that was chosen
  window.addEventListener('beforeunload', function (e) {
    if (!unsaved.size || leaving) return;
    e.preventDefault();
    e.returnValue = '';
    // Still here after the question: a button that was sending something works again (app.js), and so does this.
    setTimeout(function () {
      window.dispatchEvent(new PageTransitionEvent('pageshow', {persisted: true}));
      again.forEach(function (show) { show(); });
    }, 0);
  });
  // On the window, so after everything that may still stop it (a question first). Other forms are still asked about.
  window.addEventListener('submit', function (e) { if (!e.defaultPrevented) unsaved.delete(e.target); });
  var KEPT = 'settings-typed', refused = document.querySelector('.flash.error');

  function fields(form) {
    return Array.prototype.filter.call(form.elements, function (el) {
      return el.name && ['hidden', 'submit', 'button', 'password', 'file'].indexOf(el.type) < 0;
    });
  }
  function ticked(el) { return el.type === 'checkbox' || el.type === 'radio'; }
  function was(el) {
    if (ticked(el)) return el.defaultChecked;
    if (el.tagName !== 'SELECT') return el.defaultValue;
    var first = Array.prototype.filter.call(el.options, function (o) { return o.defaultSelected; })[0] || el.options[0];
    return first ? first.value : '';
  }
  function now(el) { return ticked(el) ? el.checked : el.value; }

  forms.forEach(function (form) {
    var actions = form.querySelector('.form-actions[data-bar]') || Array.from(form.querySelectorAll('.form-actions')).pop();
    if (!actions) return;
    var said = document.createElement('span'), undo = document.createElement('button');
    said.className = 'change-count'; said.setAttribute('role', 'status');
    undo.type = 'button'; undo.className = 'ghost'; undo.textContent = 'Undo changes'; undo.hidden = true;
    actions.append(undo, said);
    var typed = new Set();  // passwords and files have nothing to compare with

    function count() {
      var names = new Set(typed);
      fields(form).forEach(function (el) {
        // One question with several radio buttons is one change; so is each tick.
        if (now(el) !== was(el)) names.add(el.type === 'checkbox' ? el.name + '=' + el.value : el.name);
      });
      return names.size;
    }
    function show() {
      var n = count(), any = n > 0 || form.hasAttribute('data-unsaved');
      actions.classList.toggle('sticky-actions', any);
      actions.classList.toggle('change-bar', any);
      undo.hidden = !any;
      unsaved[any ? 'add' : 'delete'](form);
      said.textContent = n ? n + (n === 1 ? ' change' : ' changes') + ' not saved' : any ? 'Not saved' : '';
    }
    again.push(show);
    form.addEventListener('input', function (e) {
      if (e.target.type === 'password' || e.target.type === 'file') typed[e.target.value ? 'add' : 'delete'](e.target.name);
      show();
    });
    form.addEventListener('change', show);
    form.addEventListener('reset', function () {
      setTimeout(function () { typed.clear(); show(); form.dispatchEvent(new Event('restored')); });
    });
    undo.addEventListener('click', function () {
      if (form.hasAttribute('data-unsaved')) { leaving = true; location.assign(location.pathname + location.search); return; }
      form.reset();
      form.querySelector('input:not([type=hidden]), select, textarea').focus({preventScroll: true});
    });

    // What the browser won't send may be in a part that's folded away: open it, so it can say why.
    form.addEventListener('invalid', function (e) {
      for (var d = e.target.closest('details'); d; d = d.parentElement.closest('details')) d.open = true;
    }, true);

    /* Kept in this tab until the next page: put back only when that page is this one saying no. Not web addresses:
       a webhook's works like a password. */
    form.addEventListener('submit', function () {
      try {
        sessionStorage.setItem(KEPT, JSON.stringify({at: location.pathname, form: form.getAttribute('action'),
          values: fields(form).filter(function (el) { return el.type !== 'url'; }).map(function (el) { return [el.name, ticked(el) ? el.value : null, now(el)]; })}));
      } catch (e) { /* no room or not allowed: the form works as before */ }
    });
    var kept = null;
    try { kept = JSON.parse(sessionStorage.getItem(KEPT)); } catch (e) { /* not ours */ }
    if (kept && refused && !form.hasAttribute('data-unsaved') && kept.at === location.pathname && kept.form === form.getAttribute('action')) {
      var list = fields(form);
      kept.values.forEach(function (v) {
        var el = list.filter(function (x) { return x.name === v[0] && (v[1] === null || x.value === v[1]); })[0];
        if (!el) return;
        if (ticked(el)) el.checked = v[2]; else el.value = v[2];
        el.dispatchEvent(new Event('change', {bubbles: true}));
      });
    }
    show();
  });
  if (!(refused && forms.length)) { try { sessionStorage.removeItem(KEPT); } catch (e) { /* nothing kept */ } }

  /* -- The date a period keeps back to -------------------------------------------------------------------- */
  var MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  function said(d, style) {
    var day = d.getDate(), month = MONTHS[d.getMonth()], year = d.getFullYear();
    if (style === 'us') return month + ' ' + day + ', ' + year;
    if (style === 'iso') return year + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(day).padStart(2, '0');
    return day + ' ' + month + ' ' + year;
  }
  document.querySelectorAll('.keep').forEach(function (keep) {
    var input = keep.querySelector('input[type=number]'), box = keep.querySelector('input[type=checkbox]');
    var line = keep.querySelector('.keeps-back'), form = input.form;
    function update() {
      var n = Number(input.value), d = new Date();
      if (box) input.closest('.with-unit').classList.toggle('unused', box.checked);
      if (box && box.checked) { line.textContent = line.dataset.forever; return; }
      if (!input.checkValidity()) { line.textContent = ''; return; }
      if (line.dataset.unit === 'days') d.setDate(d.getDate() - n);
      else if ('whole' in line.dataset) { d.setDate(1); d.setMonth(d.getMonth() - n + (line.dataset.whole === 'besides' ? 0 : 1)); }  // whole months, this one too
      else {
        var day = d.getDate(); d.setDate(1);
        d.setMonth(d.getMonth() - n * (line.dataset.unit === 'years' ? 12 : 1));
        d.setDate(Math.min(day, new Date(d.getFullYear(), d.getMonth() + 1, 0).getDate()));
      }
      line.textContent = 'Nothing from before ' + said(d, form.dataset.dateStyle) + ' is kept.';
    }
    input.addEventListener('input', update);
    if (box) box.addEventListener('change', update);
    form.addEventListener('restored', update);
    update();
  });
})();
