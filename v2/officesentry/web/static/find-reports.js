/* The search over every report: what it finds as somebody types, on the Reports page, the pages under it and a client's
 * Reports tab. The answers are the page the form opens (reports_found.html), drawn in place of the list, which comes back
 * as it was when the box is cleared. Without this script the form opens that page. No dependencies.
 *
 * <form data-find-reports="id"> names the list whose place the answers take. With data-stays the page keeps its own
 * address, and a script of its own can ask for the list back ("reports:list"). */
(function () {
  var form = document.querySelector('[data-find-reports]'), list = form && document.getElementById(form.getAttribute('data-find-reports'));
  var box = form && form.querySelector('input[type=search]'), client = form && form.querySelector('select');
  if (!list) return;
  var found = document.createElement('div'), home = window.location.href;
  var stays = form.hasAttribute('data-stays'), started = stays ? '' : words(); /* the page came with answers of its own */
  var timer, asked = 0, shows = started, opens = false; /* shows: the words whose answers are on the page */
  found.className = 'reports-found';
  found.hidden = true;
  list.parentNode.insertBefore(found, list.nextSibling);

  function words() { return box.value.trim().replace(/\s+/g, ' '); }
  function address() { return form.action + '?' + new URLSearchParams(new FormData(form)); }
  function here() {
    var query = words() ? '?q=' + encodeURIComponent(words()) : '';
    return stays ? window.location.pathname + (query || window.location.hash) : address();
  }
  function swap(on) {
    found.hidden = !on;
    list.hidden = on;
    form.classList.toggle('searching', on);
  }
  function first() {
    var a = (found.hidden ? list : found).querySelector('.lib-rows a, .fam-name a');
    if (a) window.location.href = a.href;
  }
  function search() {
    var mine = ++asked, typed = words();
    if (!typed && !started) {
      shows = '';
      swap(false);
      window.history.replaceState(null, '', stays ? here() : home);
      return;
    }
    if (typed.length === 1) return;
    found.setAttribute('aria-busy', 'true');
    fetch(address(), { credentials: 'same-origin' }).then(function (r) {
      if (!r.ok || r.redirected) throw new Error();
      return r.text();
    }).then(function (html) {
      if (mine !== asked) return; /* something else has been typed since */
      var page = new DOMParser().parseFromString(html, 'text/html').getElementById('report-results');
      if (!page) throw new Error();
      found.replaceChildren.apply(found, Array.from(page.childNodes));
      found.removeAttribute('aria-busy');
      shows = typed;
      swap(true);
      window.history.replaceState(null, '', here());
      if (opens) first();
    }).catch(function () { if (mine === asked) window.location.href = address(); });
  }
  box.addEventListener('input', function () {
    opens = false;
    window.clearTimeout(timer);
    timer = window.setTimeout(search, 180);
  });
  /* Enter opens the best answer, once it's there for what's typed. */
  form.addEventListener('submit', function (e) {
    e.preventDefault();
    if (words().length < 2) return;
    if (shows === words()) { first(); return; }
    opens = true;
    window.clearTimeout(timer);
    search();
  });
  /* The list again, for a menu beside it that was pressed while the answers were showing. */
  form.addEventListener('reports:list', function () {
    if (!box.value && found.hidden) return;
    window.clearTimeout(timer);
    asked++;
    box.value = '';
    shows = '';
    swap(false);
  });
  if (client) client.addEventListener('change', function () {
    var id = parseInt(client.value, 10), query; /* nothing for every client */
    if (!client.hasAttribute('data-stay') || words()) { window.location.href = address(); return; }
    query = new URLSearchParams(window.location.search);
    query.set('tenant', id || '');
    window.location.search = query;
  });
  if (stays && words()) search();
})();

/* The Reports page's groups fold to their headings on a phone, so all of them fit a screen or two; a link to one opens
 * it. Without this script every group shows. */
(function () {
  var list = document.getElementById('report-results'), phone = window.matchMedia('(max-width: 640px)');
  if (!list || !list.classList.contains('library') || list.classList.contains('one-by-one')) return;
  var groups = Array.prototype.slice.call(list.querySelectorAll('.lib-area'));

  function fold(group, folded) {
    group.classList.toggle('folded-up', folded);
    group.querySelector('.lib-fold').setAttribute('aria-expanded', String(!folded));
  }
  function setUp() {
    if (!phone.matches || list.querySelector('.lib-fold') || groups.length < 3) return;
    groups.forEach(function (group) {
      var heading = group.querySelector('h2'), button = document.createElement('button');
      button.type = 'button';
      button.className = 'lib-fold';
      while (heading.firstChild) button.appendChild(heading.firstChild);
      button.insertAdjacentHTML('beforeend', '<svg class="icon chev" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M6 9l6 6 6-6"/></svg>');
      heading.appendChild(button);
      button.addEventListener('click', function () { fold(group, !group.classList.contains('folded-up')); });
      fold(group, '#' + group.id !== window.location.hash);
    });
  }
  setUp();
  phone.addEventListener('change', setUp);
})();
