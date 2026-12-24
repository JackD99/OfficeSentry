/* Confirming a change with Microsoft in another tab. That tab ([data-confirmed]) tells the one with the change in it
 * ([data-confirm-here]), which then says so and makes Continue its main button. Nothing but "confirmed" is passed on,
 * and the server decides whether it's true when Continue is pressed. */
(function () {
  if (!window.BroadcastChannel) return;
  var line = new BroadcastChannel('officesentry-confirmed'), box = document.querySelector('[data-confirm-here]');
  if (document.querySelector('[data-confirmed]')) line.postMessage('confirmed');
  if (!box) return;
  line.addEventListener('message', function () {
    var go = box.querySelector('[data-confirm-go]'), first = go.form.querySelector('input[type="password"]');
    box.querySelector('[data-confirm-said]').textContent = "Microsoft confirmed it's you. Continue to finish.";
    box.querySelector('form[target] button').classList.remove('primary');
    go.classList.add('primary');
    (first || go).focus();
  });
})();
