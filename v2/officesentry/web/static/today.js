/* Today: opening a line is seeing it. The line's own "Mark as seen" form is sent on the way out, so coming back to the
 * page finds it seen; without this script the button in the line's menu does the same. Opening a line's menu fills in its
 * lists. */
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
  /* The lists of colleagues and snoozes are on the page once: a line's menu gets its copies as it's opened. */
  function fill(e) {
    var summary = e.target.closest('.line-actions > summary');
    if (!summary) { return; }
    summary.parentNode.querySelectorAll('noscript[data-list]').forEach(function (gap) {
      var list = document.getElementById(gap.getAttribute('data-list')).content.firstElementChild.cloneNode(true);
      list.value = gap.getAttribute('data-chosen') || list.options[0].value;
      if (list.selectedIndex < 0) { list.selectedIndex = 0; } // handed to someone who can't see it any more
      list.setAttribute('data-was', list.value);  // what Undo goes back to (save.js)
      gap.replaceWith(list);
    });
  }
  document.addEventListener('click', fill, true);
  document.addEventListener('click', opened);
  document.addEventListener('auxclick', opened);
})();
