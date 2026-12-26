/* The report library's search: results as somebody types, from the same page the form opens, and another client's
 * numbers as soon as it's chosen. Without this script the form does both. No dependencies. */
(function () {
  var form = document.querySelector('[data-specific-search]'), box = form && form.querySelector('input[type=search]');
  var client = form && form.querySelector('select'), results = document.getElementById('specific-results');
  if (!form || !results) return;
  var first = results.innerHTML, home = window.location.href, started = box.value, timer, asked = 0;

  function address() {
    var query = new URLSearchParams(new FormData(form));
    if (!query.get('tenant')) query.delete('tenant');
    return form.action + '?' + query;
  }
  function search() {
    var mine = ++asked;
    if (!box.value.trim() && !started) {
      results.innerHTML = first;
      window.history.replaceState(null, '', home);
      return;
    }
    if (box.value.trim().length < 2) return;
    var where = address();
    results.setAttribute('aria-busy', 'true');
    fetch(where, { credentials: 'same-origin' }).then(function (r) {
      if (!r.ok || r.redirected) throw new Error();
      return r.text();
    }).then(function (html) {
      if (mine !== asked) return; /* something else has been typed since */
      var found = new DOMParser().parseFromString(html, 'text/html').getElementById('specific-results');
      if (!found) throw new Error();
      results.innerHTML = found.innerHTML;
      results.removeAttribute('aria-busy');
      window.history.replaceState(null, '', where);
    }).catch(function () { if (mine === asked) window.location.href = where; });
  }
  box.addEventListener('input', function () {
    window.clearTimeout(timer);
    timer = window.setTimeout(search, 180);
  });
  if (client) client.addEventListener('change', function () {
    var here = client.getAttribute('data-go-to');
    if (here && !box.value.trim()) window.location.href = here + (client.value ? '?tenant=' + client.value : '') + window.location.hash;
    else window.location.href = address();
  });
})();
