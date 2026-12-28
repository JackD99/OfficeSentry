/* The list of custom reports (designs.html): "Rename or move" opens one dialog, filled in from the row it's on. */
(function () {
  var dialog = document.getElementById('details-dialog');
  if (!dialog) return;
  var form = dialog.querySelector('form'), from = null;
  document.addEventListener('click', function (e) {
    var open = e.target.closest('[data-details]');
    if (open) {
      form.action = open.dataset.details;
      ['name', 'description', 'folder'].forEach(function (k) { form.elements[k].value = open.dataset[k] || ''; });
      from = open.closest('details');
      from.open = false;
      dialog.showModal();
      form.elements.name.select();
    } else if (e.target.closest('#details-dialog [data-close]')) dialog.close();
  });
  dialog.addEventListener('close', function () { if (from) from.querySelector('summary').focus(); });
})();
