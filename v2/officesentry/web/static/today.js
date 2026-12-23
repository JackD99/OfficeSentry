/* Today: opening a line is seeing it. The line's own "Mark as seen" form is sent on the way out, so coming back to the
 * page finds it seen; without this script the button in the line's menu does the same. */
(function () {
  'use strict';
  function opened(e) {
    if (e.type === 'auxclick' && e.button !== 1) { return; }
    var link = e.target.closest('a[data-opens]');
    var row = link && link.closest('.ledger-line');
    var form = row && row.querySelector('form[data-seen]');
    if (!form || !window.fetch) { return; }
    fetch(form.action, { method: 'POST', credentials: 'same-origin', keepalive: true, body: new FormData(form),
                         headers: { Accept: 'application/json' } })
      .then(function (r) {
        if (!r.ok) { return; }
        row.classList.add('seen'); // still here when they come back with the browser's Back
        form.remove();
      })
      .catch(function () {}); // not marked: the line stays new
  }
  document.addEventListener('click', opened);
  document.addEventListener('auxclick', opened);
})();
