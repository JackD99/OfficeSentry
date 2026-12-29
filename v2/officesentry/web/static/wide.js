/* Tables with more than fits (tables.js marks a scroll box .wide).
 *
 * Sideways: a line above the table says how many columns are out of sight on each side and moves to them, so
 * nobody has to reach the scrollbar under hundreds of rows to learn there are more. The box itself takes the
 * keyboard, for the arrow keys.
 *
 * On a phone, where each row is a card (.stack-sm): a row with many fields shows its first few and a button
 * for the rest. Nothing is taken off the page, so a search still finds what a card has folded away. */
(function () {
  var phone = window.matchMedia('(max-width: 640px)');
  var still = window.matchMedia('(prefers-reduced-motion: reduce)');
  var FIRST = 4;  // fields on a card before "More details"

  function hiddenColumns(box) {
    var head = box.querySelector('thead tr');
    var frame = box.getBoundingClientRect();
    var out = { left: 0, right: 0 };
    if (!head) return out;
    var pinned = 0;
    Array.prototype.forEach.call(head.cells, function (th) {
      var r = th.getBoundingClientRect();
      if (getComputedStyle(th).left !== 'auto') { pinned = Math.max(pinned, r.right - frame.left); return; }
      if (r.right > frame.right + 2) out.right++;
      else if (r.left < frame.left + pinned - 2) out.left++;
    });
    return out;
  }

  function columns(n) { return n + (n === 1 ? ' more column' : ' more columns'); }

  function button(way, box) {
    var b = document.createElement('button');
    b.type = 'button';
    b.className = 'btn sm';
    b.textContent = way < 0 ? '←' : '→';
    b.setAttribute('aria-label', way < 0 ? 'Show the columns to the left' : 'Show the columns to the right');
    b.addEventListener('click', function () {
      box.scrollBy({ left: way * box.clientWidth * 0.6, behavior: still.matches ? 'auto' : 'smooth' });
    });
    return b;
  }

  function say(box) {
    var nav = box.previousElementSibling;
    var n = hiddenColumns(box);
    var text = n.right ? columns(n.right) + ' to the right' : (n.left ? columns(n.left) + ' to the left' : '');
    var label = nav.querySelector('span');
    if (label.textContent !== text) label.textContent = text;
    nav.hidden = !text;  // over by a pixel or two: nothing is out of sight
    var ends = nav.querySelectorAll('button');
    // Not disabled: that would drop the keyboard's place on the press that reaches the end.
    ends[0].setAttribute('aria-disabled', box.scrollLeft < 2);
    ends[1].setAttribute('aria-disabled', box.scrollLeft + box.clientWidth > box.scrollWidth - 2);
  }

  function sideways(box) {
    var nav = box.previousElementSibling;
    var has = nav && nav.classList.contains('wide-nav');
    if (!box.classList.contains('wide') || phone.matches) {
      if (has) nav.remove();
      return;
    }
    if (!has) {
      nav = document.createElement('div');
      nav.className = 'wide-nav';
      nav.appendChild(document.createElement('span'));
      nav.appendChild(button(-1, box));
      nav.appendChild(button(1, box));
      box.parentNode.insertBefore(nav, box);
      box.tabIndex = 0;  // app.js does this as a page opens; a table swapped in later needs it too
    }
    say(box);
  }

  function fields(row) {
    return Array.prototype.filter.call(row.cells, function (cell, i) {
      if (!i || !cell.hasAttribute('data-label') || cell.classList.contains('row-action')) return false;
      var said = cell.textContent.trim();
      cell.classList.toggle('blank', !said);  // a label with nothing beside it tells nobody anything
      return said;
    });
  }

  function fold(table) {
    table.classList.add('few-fields');
    Array.prototype.forEach.call(table.tBodies, function (body) {
      Array.prototype.forEach.call(body.rows, function (row) {
        var cells = fields(row);
        if (cells.length < FIRST + 2) return;  // not worth a press for one more
        cells.slice(FIRST).forEach(function (cell) { cell.classList.add('extra'); });
        var more = document.createElement('button');
        more.type = 'button';
        more.className = 'btn sm ghost more-fields';
        more.setAttribute('aria-expanded', 'false');
        more.textContent = 'More details';
        var name = document.createElement('span');
        name.className = 'sr-only';
        name.textContent = ' for ' + row.cells[0].textContent.trim();
        more.appendChild(name);
        cells[FIRST - 1].appendChild(more);
      });
    });
  }

  function check() {
    document.querySelectorAll('.table-card .table-scroll, .table-scroll[class*="fit-"]:not(.compare-main)').forEach(sideways);
    if (phone.matches) document.querySelectorAll('.table-card table.stack-sm:not(.few-fields)').forEach(fold);
  }

  document.addEventListener('click', function (e) {
    var more = e.target.closest && e.target.closest('.more-fields');
    if (!more) return;
    var open = more.closest('tr').classList.toggle('all-fields');
    more.setAttribute('aria-expanded', open ? 'true' : 'false');
    more.firstChild.data = open ? 'Fewer details' : 'More details';
  });
  document.addEventListener('scroll', function (e) {
    var box = e.target;
    var nav = box.classList && box.classList.contains('table-scroll') && box.previousElementSibling;
    if (nav && nav.classList.contains('wide-nav')) say(box);
  }, true);

  // tables.js swaps tables in place and measures them again on a resize; look again after either.
  var queued = false;
  function soon() {
    if (queued) return;
    queued = true;
    requestAnimationFrame(function () { queued = false; check(); });
  }
  new MutationObserver(soon).observe(document.querySelector('main') || document.body, {
    childList: true, subtree: true, attributes: true, attributeFilter: ['class']
  });
  window.addEventListener('resize', soon);
  check();
})();
