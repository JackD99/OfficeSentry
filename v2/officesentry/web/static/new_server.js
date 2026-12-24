/* Setup > Restore from a backup: the note saved with the recovery key ("Storage: ...", a line each) fills in the form's
 * fields. The note has the recovery key in it, so it stays in the browser, and goes from the page once it's read. */
(function () {
  var box = document.querySelector('[data-note]');
  if (!box) { return; }
  var note = box.querySelector('[data-note-text]'), said = box.querySelector('[data-note-said]');
  var fields = document.querySelector('[data-note-form]').elements;
  var NAMES = { 'Storage': 'endpoint', 'Bucket': 'bucket', 'Region': 'region', 'Signature check': 'check' };
  box.hidden = false;
  note.addEventListener('input', function () {
    var filled = 0;
    note.value.split(/\r?\n/).forEach(function (line) {
      var at = line.indexOf(':'), name = NAMES[line.slice(0, at).trim()], value = line.slice(at + 1).trim();
      if (at > 0 && name && value) { fields[name].value = value; filled += 1; }
    });
    if (!filled) { said.textContent = note.value.trim() ? "That isn't the note: it has a line that starts with Storage." : ''; return; }
    note.value = '';
    said.textContent = "Filled in. You'll need the recovery key again on the next page.";
    fields.key_id.form.dispatchEvent(new Event('filled'));
    (fields.key_id.value || !fields.key_id.required ? fields.secret : fields.key_id).focus();
  });
})();
