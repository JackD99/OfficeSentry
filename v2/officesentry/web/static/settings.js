/* The Settings directory: the box leaves only the pages whose name, question or keywords hold every word typed.
   Enter opens the first one left. Without scripts the form asks the server for the same list. */
(function () {
  var box = document.getElementById('settings-q'), list = document.getElementById('settings-list');
  if (!box || !list) return;
  var none = document.getElementById('settings-none');
  function find() {
    var words = box.value.toLowerCase().split(/\s+/).filter(Boolean), any = false;
    list.querySelectorAll('section').forEach(function (section) {
      var shown = 0, onlyFound = section.hasAttribute('data-only-found') && !words.length;
      section.querySelectorAll('li').forEach(function (li) {
        li.hidden = !words.every(function (w) { return li.dataset.find.indexOf(w) >= 0; });
        if (!li.hidden) shown++;
      });
      section.hidden = !shown || onlyFound;
      any = any || !section.hidden;
    });
    none.hidden = any;
  }
  box.addEventListener('input', find);
  box.form.addEventListener('submit', function (e) {
    e.preventDefault();
    var first = box.value.trim() && list.querySelector('section:not([hidden]) li:not([hidden]) a');
    if (first) first.click();
  });
  if (box.value) find();
})();
