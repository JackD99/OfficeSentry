/* The front page of Settings: typing in the box swaps the subjects for the pages, and the things inside them, that hold
   every word typed. The ones with the words in their name come first, and Enter opens the first. Without scripts the
   form asks the server for the same lines (web/settings_pages.py, _asked and Found.rank). */
(function () {
  var box = document.getElementById('settings-q'), found = document.getElementById('settings-found');
  if (!box || !found) return;
  var list = document.getElementById('settings-list'), none = document.getElementById('settings-none');
  var rows = found.querySelector('ul'), lines = Array.from(rows.children);
  var NO_HELP = ' ' + 'a an and at by can change choose do edit find for from get has have how i in is it make me my of on one our set setting settings show somebody someone the to turn up we what where who with you your' + ' ';

  function asked() {
    var typed = box.value.toLowerCase().replace(/['’]s/g, '').replace(/\bsign(ing)? in\b/g, 'sign-in').match(/[\p{L}\p{N}_-]+/gu) || [];
    var words = typed.filter(function (w) { return NO_HELP.indexOf(' ' + w + ' ') < 0; });
    return (words.length ? words : typed).map(function (w) { return w.length > 3 && w.slice(-1) === 's' ? w.slice(0, -1) : w; });
  }
  function find() {
    var words = asked(), any = false;
    function all(text) { return words.every(function (w) { return text.indexOf(w) >= 0; }); }
    // When nothing holds every word, the lines that hold some of them, those that miss fewest first.
    function some(text) {
      var held = words.filter(function (w) { return text.indexOf(w) >= 0; }).length;
      return held ? 1 + words.length - held : 99;
    }
    function rank(by) {
      lines.forEach(function (li) {
        var r = words.length ? by(li) : 99;
        li.hidden = r === 99;
        li.dataset.rank = r;
        any = any || r < 99;
      });
    }
    rank(function (li) { return all(li.dataset.name) ? 0 : all(li.dataset.find) ? 1 : 99; });
    if (!any) rank(function (li) { return some(li.dataset.find); });
    lines.slice().sort(function (a, b) { return a.dataset.rank - b.dataset.rank; }).forEach(function (li) { rows.append(li); });
    found.hidden = !box.value.trim();
    list.hidden = !found.hidden;
    none.hidden = any;
  }
  box.addEventListener('input', find);
  box.form.addEventListener('submit', function (e) {
    e.preventDefault();
    var first = !found.hidden && rows.querySelector('li:not([hidden]) a');
    if (first) first.click();
  });
  if (box.value) find();
})();
