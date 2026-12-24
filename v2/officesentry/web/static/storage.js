/* Cloud storage forms (Settings > Backups, and Setup > Restore from a backup): what to call things, and which fields
 * there are, goes by the address. An element with [data-for="azure"] is for Azure Blob Storage, and with
 * [data-for="s3"] for every other kind. */
(function () {
  var AZURE = /^(https:\/\/)?[a-z0-9]+\.(blob\.core\.(windows\.net|usgovcloudapi\.net|chinacloudapi\.cn)|z\d+\.blob\.storage\.azure\.net)\/?$/i;
  document.querySelectorAll('[data-storage-form]').forEach(function (form) {
    var address = form.elements.endpoint;
    function show() {
      var azure = AZURE.test(address.value.trim());
      form.querySelectorAll('[data-for]').forEach(function (e) { e.hidden = (e.dataset.for === 'azure') !== azure; });
      form.elements.key_id.required = !azure;
    }
    address.addEventListener('input', function () {
      var whole = address.value.trim().split('?'), at = whole[0].replace(/^https:\/\//i, '').split('/');
      if (at[1] && AZURE.test(at[0])) {  // the address Azure shows with a SAS token has all three in it
        address.value = at[0];
        form.elements.bucket.value = at[1];
        if (whole[1]) { form.elements.secret.value = whole[1]; }
      }
      show();
    });
    form.addEventListener('filled', show);  // by the note (new_server.js)
    show();
  });
})();
