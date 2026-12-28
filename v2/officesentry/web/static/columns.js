/* Choose the columns of a list every page draws in full, such as Clients: a menu of checkboxes made from the table's
 * own headings (data-col), kept in this browser. Without script there's no menu and every column shows. */
(function () {
  function start() {
    var panel = document.querySelector('[data-columns]');
    var table = panel && document.getElementById(panel.getAttribute('data-columns'));
    if (!panel) return;
    panel.closest('details').hidden = !table;
    if (!table) return;
    var key = 'columns-' + table.id, off = [];
    try { off = JSON.parse(localStorage.getItem(key)) || []; } catch (e) { /* every column */ }
    var heads = Array.prototype.slice.call(table.tHead.rows[0].cells);

    function apply() {
      heads.forEach(function (th, i) {
        var hide = off.indexOf(th.getAttribute('data-col')) > -1;
        Array.prototype.forEach.call(table.rows, function (row) {
          if (row.cells.length === heads.length) row.cells[i].hidden = hide;
        });
      });
    }

    panel.textContent = '';
    heads.forEach(function (th) {
      var col = th.getAttribute('data-col');
      if (!col) return;
      var label = document.createElement('label'), box = document.createElement('input');
      label.className = 'col-pick';
      box.type = 'checkbox';
      box.checked = off.indexOf(col) < 0;
      box.addEventListener('change', function () {
        off = off.filter(function (c) { return c !== col; });
        if (!box.checked) off.push(col);
        try { localStorage.setItem(key, JSON.stringify(off)); } catch (e) { /* until the page is left */ }
        apply();
      });
      label.appendChild(box);
      label.appendChild(document.createTextNode(' ' + th.textContent.trim()));
      panel.appendChild(label);
    });
    apply();
  }
  document.addEventListener('rows-loaded', start);
  start();
})();
