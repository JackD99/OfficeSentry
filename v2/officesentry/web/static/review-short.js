/* One client's review (reporting_review.html). Its evidence and wording used to be on this page: an old link to a part
 * that's over there now (#check-…, #commentary, #actions) goes on to it. */
(function () {
  var evidence = document.currentScript.dataset.evidence;
  function follow() {
    var hash = location.hash;
    if (hash.length < 2 || document.getElementById(hash.slice(1))) return;
    if (/^#(check-[a-z0-9_]+|emergency-\d+|action-\d+|commentary|happened|actions|contents|notes|same|first-report|left-out|fixes-left-out|preview-card)$/.test(hash)) {
      location.replace(evidence + hash);
    }
  }
  window.addEventListener('hashchange', follow);
  follow();
})();
