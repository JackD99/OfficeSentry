/* The menu (base.html, menu.css). Every link works without this: More, your account and the phone's Menu are
 * <details>. tables.js closes any <details class="menu"> on Escape, on a click elsewhere and when another opens. */
(function () {
  var root = document.documentElement;
  var phone = document.querySelector('.mobile-bar');
  var rail = document.querySelector('.sidebar');

  /* The phone's menu covers the page: what's behind it can't be reached or scrolled until it closes, and it opens
   * with the current place in view. */
  function behind(away) {
    root.classList.toggle('menu-is-open', away);
    document.querySelectorAll('.skip-link, .content, .topbar > .brand, .topbar > .bar-client, .topbar > .bar-grade, .topbar > .bar-find').forEach(function (el) { el.inert = away; });
  }
  if (phone) {
    phone.addEventListener('toggle', function (e) {
      if (e.target !== phone) return;
      behind(phone.open);
      if (!phone.open) return;
      var panel = phone.querySelector('.phone-panel'), here = panel.querySelector('.nav a.active');
      panel.scrollTop = 0;
      if (here) panel.scrollTop = Math.max(0, here.getBoundingClientRect().bottom - panel.getBoundingClientRect().bottom + panel.clientHeight / 3);
    });
    document.addEventListener('keydown', function (e) {
      if (!phone.open || e.key !== 'Escape' || e.defaultPrevented) return;
      e.preventDefault();
      phone.open = false;
      phone.querySelector('summary').focus();
    });
  }

  /* On a phone a client's name in the bar opens the switcher in the page's header (tenant_header, _macros.html).
   * Without it, or without script, the name is a link to the client. */
  var name = document.querySelector('.bar-client'), others = document.getElementById('client-switch');
  if (name && others) {
    name.setAttribute('role', 'button');
    name.setAttribute('aria-haspopup', 'true');
    name.classList.add('opens');
    name.addEventListener('click', function (e) {
      e.preventDefault();
      e.stopPropagation();  // a click elsewhere closes an open menu (tables.js)
      others.open = !others.open;
    });
    name.addEventListener('keydown', function (e) { if (e.key === ' ') { e.preventDefault(); name.click(); } });
    others.addEventListener('toggle', function () { name.setAttribute('aria-expanded', String(others.open)); });
  }

  /* More opens under its own word, moved left where the window ends first. */
  var more = document.querySelector('.topbar .more-nav');
  if (more) {
    more.addEventListener('toggle', function () {
      var panel = more.querySelector('.menu-panel');
      panel.style.left = '';
      var over = more.open ? panel.getBoundingClientRect().right - root.clientWidth + 12 : 0;
      if (over > 0) panel.style.left = -over + 'px';
    });
  }

  /* More and your account close when the keyboard moves on from them. */
  document.querySelectorAll('.more-nav, .account-menu').forEach(function (menu) {
    menu.addEventListener('focusout', function (e) {
      if (menu.open && e.relatedTarget && !menu.contains(e.relatedTarget)) menu.open = false;
    });
  });

  /* A window made wider or narrower swaps one menu for another, so an open one closes. The page itself keeps its
   * place, and focus inside a menu that's gone moves to the page. Back to a page the browser kept finds it closed. */
  function shut() {
    var held = document.activeElement && document.activeElement.closest('.topbar, .sidebar');
    document.querySelectorAll('.mobile-bar[open], .more-nav[open], .account-menu[open]').forEach(function (d) { d.open = false; });
    if (held && !document.activeElement.getClientRects().length) {
      var main = document.getElementById('main');
      if (main) main.focus({ preventScroll: true });
    }
  }
  if (window.matchMedia) {
    ['(min-width: 40.01em)', '(min-width: 60.01em)', '(min-width: 80em)'].forEach(function (width) {
      window.matchMedia(width).addEventListener('change', shut);
    });
  }
  window.addEventListener('pageshow', function (e) { if (e.persisted) shut(); });

  /* Compact's side menu folds to its icons ([data-fold], .menu-folded on <html>), giving wide reports the room, and
   * stays folded from page to page (localStorage; base.html applies it before the page draws). */
  var button = document.querySelector('[data-fold]');
  if (!button) return;
  function show(folded) {
    root.classList.toggle('menu-folded', folded);
    button.querySelector('span').textContent = folded ? 'Unfold the menu' : 'Fold the menu';
  }
  show(root.classList.contains('menu-folded'));
  button.addEventListener('click', function () {
    var folded = !root.classList.contains('menu-folded');
    show(folded);
    try { localStorage.setItem('menu', folded ? 'folded' : 'open'); } catch (e) { /* kept for this page only */ }
    window.dispatchEvent(new Event('resize'));  // tables and the pinned header measure again
  });
  // Escape puts away the name shown beside a folded entry, until the pointer or the keyboard moves to another.
  document.addEventListener('keydown', function (e) { if (e.key === 'Escape') rail.classList.add('names-away'); });
  ['mouseover', 'focusin'].forEach(function (on) { rail.addEventListener(on, function () { rail.classList.remove('names-away'); }); });
})();
