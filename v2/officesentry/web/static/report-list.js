/* A client's Reports page (report_index.html): the menu beside the list, or the picker on a narrow screen, shows one
 * group of it, or only the reports that need somebody. What's shown is in the address, so Back and a link work. The
 * search is find-reports.js's: what it finds takes the list's place, and choosing from the menu brings the list back.
 * No dependencies. */
(function () {
  var root = document.querySelector('[data-report-list]');
  if (!root) return;
  var list = document.getElementById('client-reports'), search = root.querySelector('[data-find-reports]');
  var picker = root.querySelector('[data-pick]'), links = Array.prototype.slice.call(root.querySelectorAll('[data-show]'));
  var groups = Array.prototype.slice.call(list.querySelectorAll('[data-group]'));

  function known(key) { return links.some(function (a) { return a.getAttribute('data-show') === key; }); }
  function mark(key) {
    links.forEach(function (a) {
      if (a.getAttribute('data-show') === key) a.setAttribute('aria-current', 'true'); else a.removeAttribute('aria-current');
    });
    picker.value = key;
  }
  function count(group, shown) {
    var n = group.querySelector('.row-head .n');
    if (n) n.textContent = shown;
  }
  function show(key) {
    if (!known(key)) key = '';
    mark(key);
    groups.forEach(function (group) {
      var own = group.hasAttribute('data-picked'), shown = 0;
      group.querySelectorAll('.list-row').forEach(function (row) {
        row.hidden = key === 'needs' && !row.classList.contains('needs');
        if (!row.hidden) shown++;
      });
      group.hidden = key === 'needs' ? own || !shown : key ? group.getAttribute('data-group') !== key : own;
      count(group, shown);
    });
  }
  function fromAddress() { return decodeURIComponent(window.location.hash.slice(1)); }
  /* The top of the list, where somebody had scrolled past it. */
  function toTop() {
    if (root.getBoundingClientRect().top < 0) root.scrollIntoView();
  }
  function choose(key) {
    search.dispatchEvent(new Event('reports:list'));
    window.history.pushState(null, '', window.location.pathname + (key ? '#' + key : ''));
    show(key);
    toTop();
  }

  links.forEach(function (a) {
    a.parentNode.hidden = false;
    a.addEventListener('click', function (e) {
      if (e.ctrlKey || e.metaKey || e.shiftKey) return;
      e.preventDefault();
      choose(a.getAttribute('data-show'));
    });
  });
  picker.addEventListener('change', function () { choose(picker.value); });
  picker.parentNode.hidden = false;
  root.classList.add('ready');
  window.addEventListener('popstate', function () { search.dispatchEvent(new Event('reports:list')); show(fromAddress()); });
  show(fromAddress());
})();
