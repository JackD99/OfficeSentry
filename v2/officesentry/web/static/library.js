/* The Reports page's groups fold to their headings on a phone, so all of them fit a screen or two; a link to one, or
 * a search, opens it. Without this script every group shows. No dependencies. */
(function () {
  var library = document.getElementById('library'), phone = window.matchMedia('(max-width: 640px)');
  if (!library || library.classList.contains('one-by-one')) return;
  var groups = Array.prototype.slice.call(library.querySelectorAll('.lib-area:not([data-search-only])'));

  function fold(group, folded) {
    group.classList.toggle('folded-up', folded);
    say(group);
  }
  /* A search shows what it finds in a folded group too. */
  function say(group) {
    var open = library.classList.contains('searching') || !group.classList.contains('folded-up');
    group.querySelector('.lib-fold').setAttribute('aria-expanded', String(open));
  }
  function setUp() {
    if (!phone.matches || library.querySelector('.lib-fold') || groups.length < 3) return;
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
  document.querySelector('[data-report-search="library"]').addEventListener('input', function () {
    if (library.querySelector('.lib-fold')) groups.forEach(say);
  });
  phone.addEventListener('change', setUp);
})();
