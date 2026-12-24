/* The recovery key for cloud backups (Settings > Backups). The browser makes it, so the server never sees more than
 * its public half: an age key (age-encryption.org), which is an X25519 key pair written in Bech32.
 *   [data-recovery]  in a form: makes a key, shows it once, and holds the form until it's been pasted back.
 *   [data-recovery-test="age1..."]  checks a pasted key against the one in use. Neither sends what's pasted. */
(function () {
  var LETTERS = 'qpzry9x8gf2tvdw0s3jn54khce6mua7l', PRIVATE = 'age-secret-key-';
  var PKCS8 = [48, 46, 2, 1, 0, 48, 5, 6, 3, 43, 101, 110, 4, 34, 4, 32];  // what goes before a raw X25519 private key
  function checksum(values) {
    var g = [0x3b6a57b2, 0x26508e6d, 0x1ea119fa, 0x3d4233dd, 0x2a1462b3], c = 1;
    values.forEach(function (v) {
      var top = c >>> 25;
      c = ((c & 0x1ffffff) << 5) ^ v;
      for (var i = 0; i < 5; i++) if ((top >>> i) & 1) c ^= g[i];
    });
    return c >>> 0;
  }
  function prefixed(prefix) {
    var codes = Array.from(prefix, function (c) { return c.charCodeAt(0); });
    return codes.map(function (c) { return c >> 5; }).concat([0], codes.map(function (c) { return c & 31; }));
  }
  function regroup(values, from, to, pad) {
    var held = 0, bits = 0, out = [];
    values.forEach(function (v) {
      held = ((held << from) | v) & 0xffff;
      for (bits += from; bits >= to;) { bits -= to; out.push((held >> bits) & ((1 << to) - 1)); }
    });
    if (pad && bits) out.push((held << (to - bits)) & ((1 << to) - 1));
    return out;
  }
  function encode(prefix, bytes) {
    var data = regroup(Array.from(bytes), 8, 5, true);
    var sum = checksum(prefixed(prefix).concat(data, [0, 0, 0, 0, 0, 0])) ^ 1;
    for (var i = 5; i >= 0; i--) data.push((sum >>> (5 * i)) & 31);
    return prefix + '1' + data.map(function (v) { return LETTERS[v]; }).join('');
  }
  function decode(text) {  // a private key's 32 bytes, or null
    var found = /age-secret-key-1([02-9ac-hj-np-z]{58})/.exec(text.replace(/\s+/g, ' ').toLowerCase());
    if (!found) return null;
    var data = Array.from(found[1], function (c) { return LETTERS.indexOf(c); });
    return checksum(prefixed(PRIVATE).concat(data)) === 1 ? Uint8Array.from(regroup(data.slice(0, -6), 5, 8)) : null;
  }
  function raw(url64) {
    return Uint8Array.from(atob(url64.replace(/-/g, '+').replace(/_/g, '/')), function (c) { return c.charCodeAt(0); });
  }
  function publicOf(key) {
    return crypto.subtle.exportKey('jwk', key).then(function (jwk) { return encode('age', raw(jwk.x)); });
  }
  function code(open) {  // as cloud_backups.key_code
    return (open.slice(-12).match(/.{1,4}/g) || []).join('-');
  }
  function make() {
    return crypto.subtle.generateKey({ name: 'X25519' }, true, ['deriveBits']).then(function (pair) {
      return crypto.subtle.exportKey('jwk', pair.privateKey).then(function (jwk) {
        return { secret: encode(PRIVATE, raw(jwk.d)).toUpperCase(), open: encode('age', raw(jwk.x)) };
      });
    });
  }
  function matches(text, open) {
    var bytes = decode(text);
    if (!bytes) return Promise.resolve(false);
    return crypto.subtle.importKey('pkcs8', Uint8Array.from(PKCS8.concat(Array.from(bytes))), { name: 'X25519' }, true,
      ['deriveBits']).then(publicOf).then(function (found) { return found === open; });
  }

  document.querySelectorAll('[data-recovery]').forEach(function (box) {
    var part = function (name) { return box.querySelector('[data-recovery-' + name + ']'); };
    var pasted = part('pasted'), open = part('open'), said = part('said'), sheet = part('sheet'), secret = '';
    var fields = box.closest('form').elements;
    function write() {  // what Copy takes: the key, and where the copies it opens will be
      var where = fields.endpoint ? ['Storage: ' + fields.endpoint.value, 'Bucket: ' + fields.bucket.value]
        .concat(fields.region.value ? ['Region: ' + fields.region.value] : []).join('\n') : '';
      sheet.value = sheet.defaultValue.replace('{key}', secret).replace('{code}', code(open.value)).replace('{where}', where);
    }
    function name() {
      box.querySelectorAll('[data-recovery-code]').forEach(function (el) { el.textContent = code(open.value); });
    }
    function byHand() {  // no X25519 here: an older browser, or a page that isn't https
      part('auto').hidden = true;
      part('manual').hidden = false;
      open.type = 'text';
      open.required = true;
      part('manual').querySelector('label').append(open);
      pasted.disabled = true;
    }
    function check() {
      var text = pasted.value;
      pasted.setCustomValidity('Paste the recovery key you saved.');
      if (!text.trim()) { said.textContent = ''; return; }
      matches(text, open.value).then(function (right) {
        if (text !== pasted.value) return;
        pasted.setCustomValidity(right ? '' : "That isn't the key this browser made. Copy it again.");
        said.textContent = right ? "That's the one. Keep it somewhere safe." : "That isn't the key above.";
      });
    }
    function fresh() {
      return make().then(function (key) {
        open.value = key.open;
        part('key').textContent = key.secret;
        secret = key.secret;
        name();
        write();
        part('shown').hidden = false;
        part('again').hidden = true;
        check();
      }).catch(byHand);
    }
    if (!window.crypto || !crypto.subtle) { byHand(); return; }
    pasted.addEventListener('input', check);
    box.closest('form').addEventListener('input', write);
    part('another').addEventListener('click', function () { pasted.value = ''; fresh(); });
    if (open.value) {  // made before the server sent the form back
      part('again').hidden = false;
      name();
      check();
    } else {
      fresh();
    }
  });

  document.querySelectorAll('[data-recovery-test]').forEach(function (box) {
    var pasted = box.querySelector('input'), said = box.querySelector('output');
    pasted.addEventListener('input', function () {
      var text = pasted.value;
      if (!text.trim()) { said.textContent = ''; return; }
      if (!decode(text)) { said.textContent = "That isn't a whole recovery key. It starts with AGE-SECRET-KEY-1."; return; }
      matches(text, box.dataset.recoveryTest).then(function (right) {
        said.textContent = right ? 'Yes, that opens your newest cloud copies.' : 'No. That key is for something else, or is one you replaced.';
      }).catch(function () { said.textContent = "This browser can't check it. Try a newer one."; });
    });
  });
})();
