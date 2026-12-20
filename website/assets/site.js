/* Office Sentry website: docs search, the docs menu on phones and the "On this page" highlight. No dependencies. */
(function () {
  'use strict';

  // The docs menu starts open for laptops; on a phone it starts closed above the page.
  var menu = document.querySelector('.docs-menu');
  if (menu) {
    var narrow = window.matchMedia('(max-width: 800px)');
    function fitDocsMenu() { menu.open = !narrow.matches; }
    fitDocsMenu();
    narrow.addEventListener('change', fitDocsMenu);
  }
  // The extract and the original PDF work without JavaScript.
  var preview = document.querySelector('.paper-nav');
  if (preview) {
    var choices = preview.querySelectorAll('button');
    preview.hidden = false;
    choices.forEach(function (choice) {
      choice.addEventListener('click', function () {
        choices.forEach(function (button) {
          var active = choice === button;
          button.setAttribute('aria-pressed', String(active));
          document.getElementById(button.getAttribute('aria-controls')).hidden = !active;
        });
      });
    });
  }

  // Use the same responsive picture in the viewer. A normal link still
  // supports opening the original screenshot in a new tab.
  var product = document.querySelector('.product a');
  var zoom = document.getElementById('zoom');
  if (product && zoom && zoom.showModal) {
    var viewport = zoom.querySelector('.zoom-view');
    product.setAttribute('aria-haspopup', 'dialog');
    product.addEventListener('click', function (event) {
      if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
      event.preventDefault();
      if (!viewport.firstChild) viewport.appendChild(product.querySelector('picture').cloneNode(true));
      zoom.showModal();
      viewport.scrollTo(0, 0);
    });
    zoom.addEventListener('click', function (event) {
      if (event.target === zoom) zoom.close();
    });
  }

  // The header menu on phones closes when a link in it is followed, on Escape, or outside it.
  var headerMenu = document.querySelector('.menu');
  if (headerMenu) {
    var headerSummary = headerMenu.querySelector('summary');
    function closeHeaderMenu(restore) {
      if (!headerMenu.open) return;
      headerMenu.open = false;
      if (restore && headerSummary) headerSummary.focus();
    }
    headerMenu.addEventListener('click', function (e) {
      if (e.target.closest('a')) closeHeaderMenu(false);
    });
    document.addEventListener('keydown', function (e) {
      if (e.key === 'Escape') closeHeaderMenu(true);
    });
    document.addEventListener('click', function (e) {
      if (headerMenu.open && !headerMenu.contains(e.target)) closeHeaderMenu(false);
    });
  }

  // Compare-and-inspect example on the front page. Without script, every client stays visible.
  var sample = document.querySelector('.sample');
  if (sample) {
    var sampleButtons = Array.prototype.slice.call(sample.querySelectorAll('button[aria-controls]'));
    var sampleDetails = Array.prototype.slice.call(sample.querySelectorAll('.sample-detail'));
    var sampleJump = sample.querySelector('.sample-jump');
    function selectClient(id, move) {
      var selected = -1;
      sampleDetails.forEach(function (detail, i) {
        var on = detail.id === id;
        detail.classList.toggle('is-selected', on);
        if (on) selected = i;
      });
      if (selected < 0) return;
      sampleButtons.forEach(function (button) {
        var on = button.getAttribute('aria-controls') === sampleDetails[selected].id;
        button.setAttribute('aria-pressed', on ? 'true' : 'false');
      });
      // Build the jump from the panel index so a DOM attribute never becomes the href.
      if (sampleJump) sampleJump.setAttribute('href', '#example-' + (selected + 1));
      if (move) sampleDetails[selected].focus({ preventScroll: true });
    }
    sample.classList.add('js');
    sampleButtons.forEach(function (button) {
      button.addEventListener('click', function () {
        selectClient(button.getAttribute('aria-controls'), window.matchMedia('(max-width: 800px)').matches);
      });
    });
    selectClient(sampleButtons[0] ? sampleButtons[0].getAttribute('aria-controls') : 'example-1', false);
  }

  // Only scrollable examples and tables need an extra stop in the tab order.
  if ('ResizeObserver' in window) {
    var scrollRegions = new ResizeObserver(function (entries) {
      entries.forEach(function (entry) {
        var region = entry.target;
        if (region.scrollWidth > region.clientWidth) region.tabIndex = 0;
        else region.removeAttribute('tabindex');
      });
    });
    document.querySelectorAll('.prose pre, .table-wrap').forEach(function (region) {
      scrollRegions.observe(region);
    });
  }

  // Highlight the heading being read in "On this page".
  var tocLinks = Array.prototype.slice.call(document.querySelectorAll('.toc a'));
  if (tocLinks.length && 'IntersectionObserver' in window) {
    var byId = {};
    tocLinks.forEach(function (a) { byId[decodeURIComponent(a.hash.slice(1))] = a; });
    var visible = {};
    var observer = new IntersectionObserver(function (entries) {
      entries.forEach(function (e) { visible[e.target.id] = e.isIntersecting; });
      var first = Object.keys(byId).find(function (id) { return visible[id]; });
      if (!first) return;
      tocLinks.forEach(function (a) { a.classList.remove('active'); });
      byId[first].classList.add('active');
    }, { rootMargin: '-80px 0px -60% 0px' });
    Object.keys(byId).forEach(function (id) {
      var el = document.getElementById(id);
      if (el) observer.observe(el);
    });
  }

  // Search: the index (every page cut at its headings) loads the first time the box is used.
  var box = document.querySelector('[data-search]');
  if (!box) return;
  var input = box.querySelector('input');
  var list = box.querySelector('.search-results');
  var index = null, loading = null, active = -1;

  function load() {
    if (!loading) {
      loading = fetch('/assets/search.json').then(function (r) { return r.json(); })
        .then(function (data) {
          index = data.map(function (e) {
            return { e: e, t: e.t.toLowerCase(), h: e.h.toLowerCase(), x: e.x.toLowerCase() };
          });
        });
    }
    return loading;
  }

  function esc(s) {
    return s.replace(/[&<>"]/g, function (c) { return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]; });
  }

  // One pass over the plain text, longest words first, so a word never matches inside an earlier <mark> or an
  // escaped character.
  function mark(text, words) {
    var re = new RegExp(words.slice().sort(function (a, b) { return b.length - a.length; }).map(function (w) {
      return w.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    }).join('|'), 'gi');
    var out = '', last = 0, m;
    while ((m = re.exec(text))) {
      out += esc(text.slice(last, m.index)) + '<mark>' + esc(m[0]) + '</mark>';
      last = m.index + m[0].length;
    }
    return out + esc(text.slice(last));
  }

  function snippet(text, words) {
    var lower = text.toLowerCase(), at = lower.indexOf(words[0]);
    var start = Math.max(0, at - 40);
    var cut = text.slice(start, start + 140);
    return (start > 0 ? '…' : '') + cut + (start + 140 < text.length ? '…' : '');
  }

  function search(query) {
    var words = query.toLowerCase().split(/\s+/).filter(function (w) { return w.length > 1; });
    if (!words.length) return [];
    var hits = [];
    index.forEach(function (item) {
      var score = 0;
      for (var i = 0; i < words.length; i++) {
        var w = words[i], s = 0;
        if (item.h.indexOf(w) !== -1) s += 10;
        if (item.t.indexOf(w) !== -1) s += 4;
        if (item.x.indexOf(w) !== -1) s += 1 + Math.min(3, item.x.split(w).length - 2);
        if (!s) return;
        score += s;
      }
      hits.push({ item: item.e, score: score });
    });
    hits.sort(function (a, b) { return b.score - a.score; });
    return hits.slice(0, 12).map(function (h) { return { e: h.item, words: words }; });
  }

  function show() {
    var q = input.value.trim();
    if (!q) { list.hidden = true; return; }
    var results = search(q);
    active = -1;
    list.innerHTML = results.length ? results.map(function (r) {
      var e = r.e;
      return '<li><a href="' + esc(e.u) + '">' + (e.h ? mark(e.h, r.words) + '<small>' + esc(e.t) + '</small>' : mark(e.t, r.words)) +
        (e.x ? '<span class="snippet">' + mark(snippet(e.x, r.words), r.words) + '</span>' : '') + '</a></li>';
    }).join('') : '<li class="none">Nothing found for “' + esc(q) + '”.</li>';
    list.hidden = false;
  }

  input.addEventListener('focus', load);
  input.addEventListener('input', function () { load().then(show); });
  input.addEventListener('keydown', function (e) {
    var links = list.querySelectorAll('a');
    if (e.key === 'Escape') { list.hidden = true; input.blur(); return; }
    if (!links.length || (e.key !== 'ArrowDown' && e.key !== 'ArrowUp' && e.key !== 'Enter')) return;
    e.preventDefault();
    if (e.key === 'Enter') { (links[Math.max(active, 0)]).click(); return; }
    active = (active + (e.key === 'ArrowDown' ? 1 : -1) + links.length) % links.length;
    links.forEach(function (a, i) { a.classList.toggle('active', i === active); });
    links[active].scrollIntoView({ block: 'nearest' });
  });
  document.addEventListener('click', function (e) { if (!box.contains(e.target)) list.hidden = true; });
  // "/" jumps to the search box, as on GitHub.
  document.addEventListener('keydown', function (e) {
    if (e.key === '/' && document.activeElement === document.body) { e.preventDefault(); input.focus(); }
  });
}());
