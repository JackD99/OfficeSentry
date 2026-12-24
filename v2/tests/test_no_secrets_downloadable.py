"""No secret or private key reaches a browser, whoever asks.

One of every kind of secret Office Sentry holds is planted (each app connection's private key and the one
waiting to replace it, the audit log add-on app's and the Defender app's too, the mail app's key, client secret
and SMTP password, the Microsoft sign-in app's keys, the alert webhook's address and signing secret, the
monitoring token, a device code in flight, someone else's two-step secret, recovery codes, password hash and
session, the storage key for backups, the session and encryption keys, and every encrypted value as stored;
private keys as PEM text and as DER). Then every GET route in the URL map is opened, each download in every
format, as an Administrator, an analyst, a client account and a client account signed in with its own Microsoft
account, and every byte of every answer is searched: the page, its headers, each file inside a spreadsheet, Word
file or zip, and the page a PDF is made from. So are the log files the crawl wrote. The support package has its
own test of this (``test_support.py``).
"""

from __future__ import annotations

import base64
import io
import json
import zipfile

import pytest
from cryptography import x509
from flask import Response

from officesentry import (
    activity_log,
    alerts,
    autotask,
    cert_lifecycle,
    cloud_backups,
    cloud_log,
    connectwise,
    halopsa,
    logs,
    new_rows,
    outside_services,
    secret_tokens,
    share_links,
    sso,
    store,
    system_health,
    tenant_keys,
    totp,
)
from officesentry.certs import generate_certificate
from officesentry.crypto import Vault
from officesentry.db import utcnow
from tests.conftest import PASSWORD, PASSWORD_HASH, login, make_user
from tests.test_isolation_walk import (  # noqa: F401  (fixtures)
    _a_urls,
    _pdf_as_page,
    microsoft_client,
    sign_in_with_microsoft,
    world,
)

MAIL_SECRET = "MailClientSecretQ8~zLmN3pXv"
SMTP_PASSWORD = "SmtpPassw0rdKx93hdQQ"
WEBHOOK_KEY = "hookKeyAa11Bb22Cc33"
SIGNING_SECRET = "AlertSigningSecret55aa77bb"
AUTOTASK_SECRET = "AutotaskApiSecret*9q2Wv7"
AUTOTASK_CODE = "AUTOTASKTRACKINGID7Q3MZ5Y2"
DEVICE_CODE = "DAQABAAEAAADeviceCodeSecretZZ0123456789"
STORAGE_SECRET = "StorageApplicationKeyK004q7Zt"
SERVICE_KEY = "DocsToolKey7hJq2mWv"
CONNECTWISE, HALO = "https://api-na.myconnectwise.net", "https://msp.halopsa.com"
PSA_KEYS = {
    (connectwise.DESK, "public_key", CONNECTWISE): "CwPublicKey4nT8xQ2",
    (connectwise.DESK, "private_key", CONNECTWISE): "CwPrivateKey9sL3vB7",
    (connectwise.DESK, "client_id", CONNECTWISE): "CwClientId6hR1kD5",
    (halopsa.DESK, "client_id", HALO): "HaloClientId8pW2mZ4",
    (halopsa.DESK, "secret", HALO): "HaloClientSecret3jF7cY9",
}
OTHER_TOTP = "JBSWY3DPEHPK3PXPVICTIMTOTPAAAAAA"
OTHER_PENDING_TOTP = "KRSXG5DTNFTW4ZDBMVSXI5DVMVZGKZZA"


def _key(label: str, pem: str) -> dict[str, bytes]:
    """40 bytes from the end of an RSA private key, as PEM text (within one line, so found however its lines
    are broken) and as DER. The key's last field is private (the start holds the modulus, which the
    certificate carries too), so they're found only with the key."""
    lines = pem.strip().splitlines()[1:-1]
    return {f"{label} (PEM)": lines[-2][10:50].encode(), f"{label} (DER)": base64.b64decode("".join(lines))[-40:]}


def _setting(db, key: str, value: str) -> None:
    db.execute(
        "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )


@pytest.fixture
def planted(app, db, vault, cfg, world):  # noqa: F811
    """The isolation walk's two clients and their objects, one of every secret, and what to search for."""
    alpha, bravo, ids = world
    secrets: dict[str, str | bytes] = {}

    connection = store.get_connection(db, ids["connection_id"])
    ids["app_key"] = vault.decrypt(connection["key_enc"])
    secrets |= _key("app connection key", ids["app_key"])
    secrets |= _key("app connection's next key", cert_lifecycle.start(db, vault, ids["connection_id"], "x").key_pem)
    # The audit log add-on's own app (the walk's world switches the add-on on).
    [addon_app] = db.execute("SELECT * FROM app_connections WHERE kind = ?", (store.AUDIT,)).fetchall()
    secrets |= _key("add-on app key", vault.decrypt(addon_app["key_enc"]))
    secrets |= _key("add-on app's next key", cert_lifecycle.start(db, vault, addon_app["id"], "x").key_pem)

    # The Defender app's, which the walk's world has too.
    [defender] = db.execute("SELECT * FROM app_connections WHERE kind = ?", (store.DEFENDER,)).fetchall()
    secrets |= _key("Defender app key", vault.decrypt(defender["key_enc"]))
    secrets |= _key("Defender app's next key", cert_lifecycle.start(db, vault, defender["id"], "x").key_pem)

    mail = generate_certificate("mail")
    for key, value in {
        "mail_transport": "graph",
        "graph_tenant": "msp.onmicrosoft.com",
        "graph_client_id": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
        "graph_sender": "reports@msp.example",
        "graph_auth": "certificate",
        "graph_cert_pem": mail.cert_pem,
        "graph_key_enc": vault.encrypt(mail.key_pem),
        "graph_thumbprint": mail.thumbprint,
        "graph_cert_not_after": mail.not_after.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "graph_secret_enc": vault.encrypt(MAIL_SECRET),
        "smtp_host": "smtp.example.net",
        "smtp_port": "587",
        "smtp_security": "starttls",
        "smtp_user": "relay",
        "smtp_password_enc": vault.encrypt(SMTP_PASSWORD),
    }.items():
        _setting(db, key, value)
    secrets |= _key("mail key", mail.key_pem) | {"mail secret": MAIL_SECRET, "SMTP password": SMTP_PASSWORD}

    sign_in = sso.new_certificate(db, vault)
    sso.store_manual(
        db, vault, "12345678-1234-1234-1234-123456789012", "87654321-4321-4321-4321-210987654321", "commercial", "", "x"
    )
    secrets |= _key("sign-in app key", sign_in.key_pem)
    secrets |= _key("sign-in app's next key", sso.new_certificate(db, vault, replace=True).key_pem)

    alerts.save_settings(
        db,
        {
            "alerts.enabled": "1",
            "alerts.url_enc": vault.encrypt(f"https://hooks.example.net/notify/{WEBHOOK_KEY}"),
            "alerts.secret_enc": vault.encrypt(SIGNING_SECRET),
            "alerts.system": "1",
        },
    )
    secrets |= {"webhook key": WEBHOOK_KEY, "signing secret": SIGNING_SECRET}
    secrets |= {"key for the codes of rows": new_rows.row_key(db, vault).decode()}

    # Autotask, connected and turned on, so its page shows everything it does.
    autotask.save_settings(
        db,
        {
            "autotask.enabled": "1",
            "autotask.username": "officesentry@msp.example",
            "autotask.secret_enc": vault.encrypt(AUTOTASK_SECRET),
            "autotask.code_enc": vault.encrypt(AUTOTASK_CODE),
            "autotask.zone_api": "https://webservices5.autotask.net/ATServicesRest/",
            "autotask.zone_web": "https://ww5.autotask.net/",
            "autotask.checked_at": utcnow(),
            "autotask.choices": '{"status": [[1, "New", true]], "priority": [[1, "High", false], [2, "Medium", true]]}',
            "autotask.status": "1",
            **{f"autotask.priority_{p}": "1" for p in autotask.PRIORITY_SEVERITIES},
        },
    )
    secrets |= {"Autotask secret": AUTOTASK_SECRET, "Autotask tracking identifier": AUTOTASK_CODE}

    # ConnectWise PSA and HaloPSA, whose keys the page only ever says are saved.
    for (desk, name, address), key in PSA_KEYS.items():
        s = {f"{desk.key}.site": address, f"{desk.key}.enabled": "1", f"{desk.key}.checked_at": utcnow()}
        desk.save_settings(db, s | ({"connectwise.company": "msp"} if desk.key == "connectwise" else {}))
        outside_services.save_key(db, vault, desk.key, name, address, key)
        secrets[f"their {desk.name} {name}"] = key
    # A connected service's key, before the worker seals it.
    outside_services.save_key(db, vault, "docs", "api_key", "https://docs.storage.example", SERVICE_KEY)
    secrets["service key"] = SERVICE_KEY

    # Cloud storage for backups, with the key that opens it as the portal keeps it when no worker has published one.
    recovery_private, recovery_public = cloud_backups.new_identity()
    storage = {
        "provider": "other",
        "endpoint": "https://s3.storage.example",
        "region": "us-east-1",
        "bucket": "msp-backups",
        "key_id": "KEYID123",
        "recovery_public": recovery_public,
    }
    cloud_backups.save(db, vault, storage, STORAGE_SECRET, "x")
    secrets |= {"storage key": STORAGE_SECRET, "recovery key": recovery_private}

    secrets["monitoring token"] = system_health.new_token(db).removeprefix("osh_")
    secrets["monitoring token's hash"] = db.execute(
        "SELECT value FROM settings WHERE key = ?", (system_health.TOKEN_KEY,)
    ).fetchone()[0]

    admin = make_user(db, "admin")
    now = utcnow()
    for purpose in ("connection", "sign_in"):
        db.execute(
            "INSERT INTO setup_sign_ins (user_id, cloud, tenant, name, device_code_enc, user_code, verification_uri,"
            " poll_seconds, expires_at, status, created_at, updated_at, purpose) VALUES (?, 'commercial',"
            " 'organizations', 'App', ?, 'ABCD-EFGH', 'https://microsoft.com/devicelogin', 5,"
            " '2999-01-01T00:00:00Z', 'waiting', ?, ?, ?)",
            (admin, vault.encrypt(DEVICE_CODE), now, now, purpose),
        )
    secrets["device code"] = DEVICE_CODE

    # Someone else, with two-step sign-in and a recovery code, signed in in another browser.
    other = make_user(db, "other", role="analyst", all_tenants=True)
    browser = app.test_client()
    assert login(browser, "other").status_code == 302
    with browser.session_transaction() as session:
        secrets["their session token"] = session["sid"]
    secrets["their session's hash"] = db.execute(
        "SELECT token_hash FROM sessions WHERE user_id = ?", (other,)
    ).fetchone()[0]
    db.execute(
        "UPDATE users SET totp_secret_enc = ?, totp_pending_enc = ?, totp_enabled_at = ? WHERE id = ?",
        (vault.encrypt(OTHER_TOTP), vault.encrypt(OTHER_PENDING_TOTP), now, other),
    )
    recovery_key = totp.recovery_key(db, vault)
    code_hash = totp.hash_recovery_code("abcde-fghjk", recovery_key)
    db.execute("INSERT INTO user_recovery_codes (user_id, code_hash) VALUES (?, ?)", (other, code_hash))
    secrets |= {
        "their two-step secret": OTHER_TOTP,
        "their two-step secret, grouped": totp.grouped(OTHER_TOTP),
        "their pending two-step secret": OTHER_PENDING_TOTP,
        "a recovery code's hash": code_hash.removeprefix("hmac:"),
        "the recovery code key": recovery_key.decode(),
        "a password hash": PASSWORD_HASH.split("$", 1)[1],
        "a password": PASSWORD,
        "the session key": cfg.secret_key,
        "the encryption key": cfg.encryption_keys[0],
    }

    # A link for an auditor to A's evidence, made by someone else.
    user = db.execute("SELECT * FROM users WHERE id = ?", (other,)).fetchone()
    _, ends = share_links.check(db, alpha, "Planted auditor", 7)
    _, link = share_links.create(db, user, alpha, "cyber-essentials", "CE", "Planted auditor", ends, "<p>Pack</p>", {})
    secrets |= {"an auditor's link": link, "an auditor's link's hash": secret_tokens.digest(link)}

    # The worker's own key, and the certificate keys sealed to it, as they are once the worker has started.
    worker_keys = tenant_keys.TenantKeys([tenant_keys.new_key()])
    assert tenant_keys.reseal(db, Vault(cfg.encryption_keys, worker_keys)) == 6
    secrets["the worker's own key"] = worker_keys.stored()[0]

    # Every encrypted value as stored.
    for table, column in (
        ("app_connections", "key_enc"),
        ("app_connections", "next_key_enc"),
        ("users", "totp_secret_enc"),
        ("users", "totp_pending_enc"),
        ("setup_sign_ins", "device_code_enc"),
        ("backup_destinations", "secret_enc"),
        ("service_keys", "value_enc"),
    ):
        for (value,) in db.execute(f"SELECT {column} FROM {table} WHERE {column} IS NOT NULL AND {column} != ''"):
            secrets[f"{table}.{column} as stored ({value[-8:]})"] = value[-40:]
    for key, value in db.execute(
        "SELECT key, value FROM settings WHERE key LIKE '%\\_enc' ESCAPE '\\' AND value != ''"
    ):
        secrets[f"settings {key} as stored"] = value[-40:]
    return alpha, bravo, ids, secrets


def _carries(data: bytes, secrets: dict[str, str | bytes]) -> list[str]:
    return [
        label for label, secret in secrets.items() if (secret if isinstance(secret, bytes) else secret.encode()) in data
    ]


def _found(resp, secrets: dict[str, str | bytes]) -> list[str]:
    """Which secrets the answer carries: in its body, its headers or any file inside it."""
    body = resp.get_data()
    parts = [("body", body), ("headers", str(resp.headers).encode())]
    if body[:2] == b"PK":
        with zipfile.ZipFile(io.BytesIO(body)) as z:
            parts += [(name, z.read(name)) for name in z.namelist()]
    return [f"{label} in {where}" for where, data in parts for label in _carries(data, secrets)]


def _urls(app, db, alpha: int, ids: dict):
    """The isolation walk's GET routes with real ids (every download in every format), and the certificates
    waiting to replace the current ones."""
    for _, url in _a_urls(app, db, alpha, ids):
        yield url
        if url.endswith("certificate.cer"):
            yield url + "?which=next"


@pytest.mark.parametrize("who", ["admin", "analyst", "client", "client-by-microsoft"])
@pytest.mark.usefixtures("full_client_portal", "no_download_limits")
def test_no_secret_on_any_page_or_download(app, client, db, cfg, vault, planted, _pdf_as_page, who):  # noqa: F811
    alpha, bravo, ids, secrets = planted
    if who == "client-by-microsoft":
        # One of A's people, signed in with their own work account (granted B too, which counts for nothing),
        # through the sign-in app whose keys were planted.
        microsoft_client(db, vault, who, alpha, [alpha, bravo])
        sign_in_with_microsoft(client, who)
    else:
        if who != "admin":
            make_user(db, who, role=who, tenants=[alpha, bravo])
        assert login(client, who).status_code == 302
    with client.session_transaction() as session:
        secrets = {**secrets, "their own session token": session["sid"]}
    leaks, opened = [], 0
    for url in _urls(app, db, alpha, ids):
        resp = client.get(url)
        opened += resp.status_code == 200
        if found := _found(resp, secrets):
            leaks.append((url, resp.status_code, found))
    for process in logs.PROCESSES:
        leaks += [
            (f"{process} log", 0, label)
            for label in _carries(logs.tail(cfg.data_dir, process, 10**7).encode(), secrets)
        ]
    assert opened >= {"admin": 270, "analyst": 230, "client": 60, "client-by-microsoft": 60}[who], opened
    assert not leaks, "\n".join(map(str, leaks))


def test_the_crawl_sees_the_planted_settings(client, db, vault, planted):
    """The search finds a key wherever one is, and the pages that would show a secret open with the setting
    around it, so the crawl isn't vacuous."""
    _, _, ids, secrets = planted
    pem = ids["app_key"]
    der = base64.b64decode("".join(pem.strip().splitlines()[1:-1]))
    assert _found(Response(pem), secrets) == ["app connection key (PEM) in body"]
    assert _found(Response(der), secrets) == ["app connection key (DER) in body"]
    login(client, "admin")
    assert b"ABCD-EFGH" in client.get("/admin/connections").data
    assert b"reports@msp.example" in client.get("/admin/email").data
    assert b"12345678-1234-1234-1234-123456789012" in client.get("/admin/sign-in").data
    assert alerts.masked_url(vault, alerts.settings(db)).encode() in client.get("/admin/alerts").data
    for url in (
        f"/admin/connections/{ids['connection_id']}/certificate.cer?which=next",
        "/admin/email/mail-certificate.cer",
        "/admin/sign-in/certificate.cer?which=next",
    ):
        resp = client.get(url)
        assert resp.status_code == 200 and x509.load_der_x509_certificate(resp.data), url  # the public half only


def test_no_secret_in_what_the_activity_logs_copy_sends(client, db, planted):
    """The log isn't meant to hold any. Every form that takes a secret is sent with one, and what would go to the cloud
    storage (``cloud_log``) is searched. Then one of every kind is put in the log, to see
    that the copy leaves it out."""
    _, _, ids, secrets = planted
    typed = {
        name: f"Typed-{name}-4f7Kq9"
        for name in ("smtp", "graph", "webhook", "alerts", "user", "autotask", "code", "psa")
    }
    login(client, "admin")
    graph = {"graph_tenant": "msp.onmicrosoft.com", "graph_client_id": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"}
    smtp = {
        "smtp_host": "smtp.example.com",
        "smtp_port": "587",
        "smtp_security": "starttls",
        "smtp_from": "a@b.example",
    }
    psa = {"client_id": typed["psa"], "secret": typed["code"]}
    hook = f"https://hooks.example.com/{typed['webhook']}"
    alert = {"enabled": "1", "format": "teams", "url": hook, "min_severity": "high", "secret": typed["alerts"]}
    storage = {"endpoint": "s3.eu-central-003.backblazeb2.com", "bucket": "others", "key_id": "0031234567890ab"}
    storage |= {"secret": STORAGE_SECRET, "recovery_public": cloud_backups.new_identity()[1]}
    for path, form in (
        ("/admin/email", {"mail_transport": "smtp", "smtp_user": "relay", "smtp_password": typed["smtp"], **smtp}),
        (
            "/admin/email",
            {"mail_transport": "graph", "graph_auth": "secret", "graph_secret": typed["graph"], **graph}
            | {"graph_sender": "reports@msp.example"},
        ),
        ("/admin/alerts", alert),
        ("/admin/autotask", {"username": "x@msp.example", "secret": typed["autotask"], "code": typed["code"]}),
        ("/admin/halopsa", {"min_severity": "high", "unmapped": "own", "site": "psa.example"} | psa),
        ("/admin/users", {"username": "new.person", "password": typed["user"], "role": "analyst"}),
        ("/admin/status/token", {}),
        ("/admin/backups/cloud", storage),
        ("/admin/backups/cloud/log", {}),
        (f"/admin/connections/{ids['connection_id']}/replace", {}),
        ("/logout", {}),
        ("/login", {"username": "admin", "password": typed["user"]}),
        ("/login", {"username": typed["user"], "password": typed["user"]}),
    ):
        assert client.post(path, data=form).status_code < 500, path

    def sent():
        rows = [activity_log.entry(db, r[0]) for r in db.execute("SELECT id FROM audit_log ORDER BY id").fetchall()]
        return [json.dumps(cloud_log._entry(r, {}), ensure_ascii=False) for r in rows]

    everything = secrets | {f"typed for {k}": v for k, v in typed.items()}
    logged = "\n".join(sent())
    assert not [label for label, s in everything.items() if isinstance(s, str) and s in logged]
    for action in (
        "mail_settings_updated",
        "alert_settings_updated",
        "user_created",
        "backup_cloud_log_on",
        "login_failed",
    ):
        assert action in logged, action
    # Bare words somebody made up, and codes a phone or Microsoft takes, look like nothing in particular. Keys, tokens
    # and what's stored encrypted do.
    bare = {
        "mail secret",
        "SMTP password",
        "webhook key",
        "signing secret",
        "storage key",
        "service key",
        "a password",
        "device code",
    }
    bare |= {
        k for k in everything if k.startswith(("their ", "Autotask", "autotask", "typed for", "the session", "backup"))
    }
    db.execute("DELETE FROM audit_log")
    for label, s in secrets.items():
        if isinstance(s, str):
            db.execute("INSERT INTO audit_log (ts, action, detail) VALUES ('x', ?, ?)", (label, f"it was {s} there"))
    left = {json.loads(e)[3] for e in sent() if secrets[json.loads(e)[3]] in json.loads(e)[6]}
    assert left <= bare, left - bare
