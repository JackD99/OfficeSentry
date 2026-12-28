"""Watching for misuse of Office Sentry's own Microsoft app: what the nightly look finds, what it takes for ours, what
it says when it couldn't look, the alerts and the page."""

from __future__ import annotations

import base64
import json
import re
import uuid
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, unquote, urlsplit

import pytest
import responses

from officesentry import certs, entra, own_app, portal_alerts, store, token_ids
from officesentry.collectors.connection import GLOBAL_READER
from officesentry.db import iso
from officesentry.entra import DEFENDER_APP_ID
from officesentry.graph import GraphClient
from officesentry.worker import execute_run
from tests import graphdata as gd
from tests.conftest import PASSWORD, login, make_user

V1 = "https://graph.microsoft.com/v1.0"
BETA = "https://graph.microsoft.com/beta"
APP = gd.OUR_APP
OURS, OTHERS = "203.0.113.10", "198.51.100.77"
NOW = datetime.now(UTC).replace(microsecond=0)
FOREIGN = "AB" * 20  # a thumbprint that isn't ours


def when(hours: float = 0) -> str:
    return iso(NOW - timedelta(hours=hours))


def sign_in(ip=OURS, hours=1.0, **more) -> dict:
    guid = str(uuid.uuid4())
    return {
        "id": guid,
        "appId": APP,
        "createdDateTime": when(hours),
        "ipAddress": ip,
        "location": {"city": "Leeds", "countryOrRegion": "GB"},
        "status": {"errorCode": 0},
        "signInEventTypes": ["servicePrincipal"],
        "resourceDisplayName": "Microsoft Graph",
        "clientCredentialType": "certificate",
        "servicePrincipalCredentialKeyId": "k-ours",
        "uniqueTokenIdentifier": base64.b64encode(guid.encode()).decode(),
        **more,
    }


def secret(key="s-1", /, **more) -> dict:
    return {"keyId": key, "displayName": "test", "startDateTime": when(5), "endDateTime": when(-999), **more}


class Clock(datetime):
    """The collector's clock, where a test says what time it is."""

    at = NOW

    @classmethod
    def now(cls, tz=None):
        return cls.at


class Tenant:
    """What Microsoft answers about the app in one client."""

    def __init__(self):
        self.sp = {"id": "sp-us", "appId": APP, "keyCredentials": [], "passwordCredentials": []}
        self.registration = None
        self.federated, self.owners, self.groups = [], [], []
        self.assignments, self.definitions = [], []
        self.sign_ins = []
        self.fails = {}  # a part of the path -> (status, body)
        self.asked = []

    def answer(self, request):
        parts = urlsplit(request.url)
        self.asked.append(parts)
        for part, (status, body) in self.fails.items():
            if part in parts.path:
                return status, {}, json.dumps(body)
        for path, one in (("/servicePrincipals", self.sp), ("/applications", self.registration)):
            if one and parts.path.endswith(f"{path}/{one['id']}"):
                return 200, {}, json.dumps({k: one[k] for k in ("id", "keyCredentials")})
        if parts.path.endswith("/servicePrincipals"):
            rows = _listed(self.sp)
        elif parts.path.endswith("/applications"):
            rows = _listed(self.registration)
        elif parts.path.endswith("/federatedIdentityCredentials"):
            rows = self.federated
        elif parts.path.endswith("/owners"):
            rows = self.owners
        elif parts.path.endswith("/transitiveMemberOf"):
            rows = self.groups
        elif parts.path.endswith("/roleAssignments"):
            rows = self.assignments
        elif parts.path.endswith("/roleDefinitions"):
            rows = self.definitions
        else:
            since = re.search(r"createdDateTime ge (\S+)", parse_qs(parts.query)["$filter"][0]).group(1)
            rows = [r for r in self.sign_ins if r["createdDateTime"] >= since]
        return 200, {}, json.dumps({"value": rows})


def _listed(one) -> list[dict]:
    """An app as Microsoft lists it: without the certificates, which it only gives for one app by its ID."""
    return [one | {"keyCredentials": [c | {"key": None} for c in one["keyCredentials"]]}] if one else []


@pytest.fixture
def alpha(db, two_tenants):
    return two_tenants[0]


@pytest.fixture
def ours(db, connection_id) -> str:
    return db.execute("SELECT thumbprint FROM app_connections WHERE id = ?", (connection_id,)).fetchone()[0].upper()


def look(db, tenant_id, tenant) -> dict:
    with responses.RequestsMock(assert_all_requests_are_fired=False) as rsps:
        rsps.add_callback(responses.GET, re.compile(r"https://graph\.microsoft\.com/.*"), callback=tenant.answer)
        store.enqueue_run(db, tenant_id, "own_app")
        run = store.claim_next_run(db)
        status = execute_run(db, run, lambda t, c: GraphClient(lambda: "t", sleep=lambda s: None))
    found = store.run_objects(db, run["id"], own_app.STATUS)
    return {"run": status, **(found[0] if found else {})}


def signs(db, tenant_id=None) -> list[tuple]:
    rows = own_app.open_signs(db)
    return sorted((r["kind"], r["subject"]) for r in rows if tenant_id in (None, r["tenant_id"]))


def told(db, at=None) -> list[own_app.Told]:
    found, marks = own_app.to_tell(db, at or NOW)
    own_app.told(db, at or NOW, marks)
    return found


def known_address(db, address=OURS):
    own_app.confirm_address(db, address, "admin")


# -- IDs and thumbprints --------------------------------------------------------------------------------------------


def _token(guid: str) -> str:
    uti = base64.urlsafe_b64encode(uuid.UUID(guid).bytes_le).decode().rstrip("=")
    body = base64.urlsafe_b64encode(json.dumps({"uti": uti}).encode()).decode().rstrip("=")
    return f"e30.{body}.sig"


def test_a_tokens_id_and_its_sign_ins_are_the_same_in_every_form():
    row = sign_in()
    uti = base64.urlsafe_b64encode(uuid.UUID(row["id"]).bytes_le).decode().rstrip("=")
    assert token_ids.same_id(uti) == token_ids.same_id(row["uniqueTokenIdentifier"]) == row["id"]


@pytest.mark.parametrize("value", [None, "", 7, "not base64!", "YWJj", "=" * 22, "é" * 22])
def test_an_id_in_no_known_form_is_none(value):
    assert token_ids.same_id(value) is None


@pytest.mark.parametrize("token", ["", "opaque", "a.b", "a.!!.c", None, "e30.W10.x"])
def test_a_token_that_cant_be_read_is_ignored(token, db):
    token_ids.note(token)
    token_ids.keep(db)
    assert db.execute("SELECT COUNT(*) FROM own_app_tokens").fetchone()[0] == 0


def test_thumbprints_in_every_form_microsoft_gives():
    hexed = "0A" * 20
    raw = bytes.fromhex(hexed)
    for form in (hexed, hexed.lower(), base64.b64encode(raw).decode(), base64.b64encode(hexed.encode()).decode()):
        assert own_app.thumbprint(form) == hexed
    for other in (None, "", "zz", 5, base64.b64encode(b"short").decode()):
        assert own_app.thumbprint(other) is None


def test_old_token_ids_are_removed(db):
    for days, token_id in ((1, "new"), (30, "old")):
        db.execute("INSERT INTO own_app_tokens VALUES (?, ?)", (token_id, iso(NOW - timedelta(days=days))))
    token_ids.prune(db, NOW)
    assert [r[0] for r in db.execute("SELECT token_id FROM own_app_tokens")] == ["new"]


# -- What can sign in as the app --------------------------------------------------------------------------------


def test_nothing_but_ours_is_clear(db, alpha, ours):
    t = Tenant()
    t.sign_ins = [sign_in(servicePrincipalCredentialThumbprint=ours)]
    known_address(db)
    status = look(db, alpha, t)
    assert (status["run"], status["credentials"], status["sign_ins"], status["count"]) == (
        "succeeded",
        "read",
        "read",
        1,
    )
    assert signs(db) == [] and told(db) == []
    [client] = own_app.overview(db, [store.get_tenant(db, alpha)]).clients
    assert client.state == own_app.CLEAR


def _secret(t):
    t.sp["passwordCredentials"] = [secret()]


def _certificate(t):
    t.sp["keyCredentials"] = [secret("c-1", customKeyIdentifier=base64.b64encode(bytes.fromhex(FOREIGN)).decode())]


def _unreadable_certificate(t):
    t.sp["keyCredentials"] = [secret("c-1", customKeyIdentifier=None)]


def _registered_secret(t):
    t.registration = {"id": "reg", "appId": APP, "keyCredentials": [], "passwordCredentials": [secret()]}


def _federated(t):
    t.registration = {"id": "reg", "appId": APP, "keyCredentials": [], "passwordCredentials": []}
    t.federated = [{"id": "f-1", "name": "gh", "issuer": "https://token.example", "subject": "repo"}]


def _secret_used(t):
    t.sign_ins = [
        sign_in(OTHERS, h, clientCredentialType="clientSecret", servicePrincipalCredentialKeyId="s-1") for h in (1, 2)
    ]


def _certificate_used(t):
    t.sign_ins = [sign_in(OTHERS, h, servicePrincipalCredentialThumbprint=FOREIGN) for h in (1, 2)]


def _federated_used(t):
    t.sign_ins = [sign_in(OTHERS, clientCredentialType="federatedIdentityCredential", federatedCredentialId="f-1")]


def _elsewhere(t):
    t.sign_ins = [sign_in(OTHERS, h) for h in (1, 2, 3)]


@pytest.mark.parametrize(
    ("change", "kind", "severity"),
    [
        (_secret, "secret", "critical"),
        (_certificate, "certificate", "critical"),
        (_unreadable_certificate, "certificate", "critical"),
        (_registered_secret, "secret", "critical"),
        (_federated, "federated", "critical"),
        (_secret_used, "secret_used", "critical"),
        (_certificate_used, "certificate_used", "critical"),
        (_federated_used, "federated_used", "critical"),
        (_elsewhere, "address", "high"),
    ],
)
def test_each_sign_is_one_alert_and_no_more_the_next_night(db, alpha, change, kind, severity):
    known_address(db)
    t = Tenant()
    change(t)
    look(db, alpha, t)
    assert [k for k, _ in signs(db)] == [kind]
    [alert] = told(db)
    assert alert.severity == severity and "Alpha Ltd" in alert.detail
    look(db, alpha, t)
    assert told(db, NOW + timedelta(days=1)) == []
    [client] = own_app.overview(db, [store.get_tenant(db, alpha)]).clients
    assert client.state == own_app.ATTENTION


def _connection(db, tenant_id, **result):
    """What the connection check stored just before."""
    base = {"client_id": APP, "permissions_checked": True, "roles_checked": True, "granted": [], "missing": []}
    store.enqueue_run(db, tenant_id, "connection")
    run = store.claim_next_run(db)["id"]
    store.add_objects(db, run, "connection", [("connection", {"other": [], "roles": [], **base, **result})])
    db.execute("UPDATE runs SET status = 'succeeded', finished_at = ? WHERE id = ?", (when(), run))


@pytest.mark.parametrize(
    ("result", "sign", "severity"),
    [
        ({"other": ["User.ReadWrite.All"]}, ("permission", "User.ReadWrite.All"), "critical"),
        ({"other": ["Mail.Read"]}, ("permission", "Mail.Read"), "high"),
        ({"roles": ["Global Reader", "Global Administrator"]}, ("role", "Global Administrator"), "critical"),
        ({"roles": ["Security Reader"]}, ("role", "Security Reader"), "high"),
        # One the client made, which its name says nothing about.
        ({"roles": ["Security Reader (custom role)"]}, ("role", "Security Reader (custom role)"), "critical"),
        ({"roles": ["Another admin role"]}, ("role", "Another admin role"), "critical"),
    ],
)
def test_access_nobody_asked_for_is_one_alert(db, alpha, result, sign, severity):
    _connection(db, alpha, **result)
    look(db, alpha, Tenant())
    assert signs(db) == [sign]
    [alert] = told(db)
    assert alert.severity == severity
    look(db, alpha, Tenant())
    assert told(db, NOW + timedelta(days=1)) == []


def test_after_a_restore_on_the_command_line_the_next_look_reads_all_there_is(db, alpha, monkeypatch):
    def since(t):
        [found] = [p for p in t.asked if p.path.endswith("/signIns")]
        return re.search(r"createdDateTime ge (\S+)", parse_qs(found.query)["$filter"][0]).group(1)

    monkeypatch.setattr("officesentry.collectors.own_app.datetime", Clock)
    look(db, alpha, before := Tenant())
    assert since(before) > iso(NOW - timedelta(days=8))
    db.execute("INSERT INTO settings VALUES (?, ?)", (own_app.RESTORED, iso(NOW + timedelta(minutes=1))))
    Clock.at = NOW + timedelta(minutes=2)
    look(db, alpha, after := Tenant())
    assert since(after) == iso(Clock.at - timedelta(days=30))
    Clock.at = NOW + timedelta(minutes=3)
    look(db, alpha, third := Tenant())  # only once: that look was after it
    assert since(third) > iso(NOW - timedelta(days=8))


def test_after_a_restore_a_client_the_backup_has_no_look_for_is_read_as_far_back(db, alpha):
    db.execute("INSERT INTO settings VALUES (?, ?)", (own_app.RESTORED, iso(NOW - timedelta(minutes=1))))
    look(db, alpha, first := Tenant())
    [found] = [p for p in first.asked if p.path.endswith("/signIns")]
    asked = re.search(r"createdDateTime ge (\S+)", parse_qs(found.query)["$filter"][0]).group(1)
    assert iso(NOW - timedelta(days=31)) < asked < iso(NOW - timedelta(days=29))


def _through_a_group(name, template="x"):
    return {"@odata.type": "#microsoft.graph.directoryRole", "displayName": name, "roleTemplateId": template}


def test_a_role_through_a_group_is_a_sign_too(db, alpha):
    _connection(db, alpha, roles=["Global Reader"])
    t = Tenant()
    t.groups = [
        {"@odata.type": "#microsoft.graph.group", "displayName": "User Administrator"},
        _through_a_group("Global Reader", GLOBAL_READER),
        _through_a_group("User Administrator"),
        _through_a_group(None),
    ]
    look(db, alpha, t)
    assert sorted(signs(db)) == [("role", "Another admin role"), ("role", "User Administrator")]
    # What couldn't be read isn't taken for gone.
    t.fails = {"/transitiveMemberOf": (403, {"error": {"code": "Authorization_RequestDenied", "message": "no"}})}
    assert look(db, alpha, t)["run"] == "partial"
    assert len(signs(db)) == 2
    t.fails, t.groups = {}, []
    look(db, alpha, t)
    assert signs(db) == []


def test_a_role_a_client_made_is_found_through_a_group(db, alpha):
    _connection(db, alpha, roles=["Global Reader"])
    t = Tenant()
    t.groups = [
        {"@odata.type": "#microsoft.graph.group", "id": "g-1", "displayName": "Tools", "isAssignableToRole": True},
        {"@odata.type": "#microsoft.graph.group", "id": "g-2", "displayName": "Everyone", "isAssignableToRole": False},
    ]
    t.assignments = [{"principalId": "g-1", "roleDefinitionId": "made-here"}]
    t.definitions = [{"id": "made-here", "displayName": "Security Reader", "isBuiltIn": False}]
    look(db, alpha, t)
    assert signs(db) == [("role", "Security Reader (custom role)")]
    asked = [parse_qs(p.query)["$filter"][0] for p in t.asked if p.path.endswith("/roleAssignments")]
    assert asked == ["principalId eq 'g-1'"]


def test_the_defender_apps_permissions_on_the_main_app_arent_a_sign(db, alpha):
    _connection(db, alpha, other=["Defender Machine.Read.All", "Defender Machine.Isolate"])
    look(db, alpha, Tenant())
    assert signs(db) == [("permission", "Defender Machine.Isolate")]


def test_a_permission_office_sentry_used_to_ask_for_isnt_a_sign(db, alpha, monkeypatch):
    _connection(db, alpha, other=["Old.Read.All", "Mail.Read"])
    monkeypatch.setattr(entra, "NO_LONGER_ASKED", frozenset({"Old.Read.All"}))
    look(db, alpha, Tenant())
    assert signs(db) == [("permission", "Mail.Read")]


def test_our_own_certificate_on_the_registration_isnt_a_sign(db, alpha, ours, connection_id):
    t = Tenant()
    t.registration = {
        "id": "reg",
        "appId": APP,
        "keyCredentials": [secret("k", customKeyIdentifier=ours, key=_der(db, connection_id))],
        "passwordCredentials": [],
        "servicePrincipalLockConfiguration": {"isEnabled": True, "allProperties": True},
    }
    t.owners = [{"id": "u", "displayName": "Sam", "userPrincipalName": "sam@msp.example"}]
    status = look(db, alpha, t)
    assert signs(db) == []
    assert status["locked"] is True and status["owners"] == ["sam@msp.example"]
    [seen] = own_app.overview(db, [store.get_tenant(db, alpha)]).registrations
    assert seen["locked"] is True


def _der(db, connection_id) -> str:
    pem = db.execute("SELECT cert_pem FROM app_connections WHERE id = ?", (connection_id,)).fetchone()[0]
    return base64.b64encode(certs.cert_der(pem)).decode()


def test_the_certificate_itself_says_whose_it_is(db, alpha, ours, connection_id):
    mine, another = _der(db, connection_id), certs.key_credential(certs.generate_certificate("Another").cert_pem)["key"]
    pem = base64.b64encode(certs.generate_certificate("Another").cert_pem.encode()).decode()
    t = Tenant()
    t.registration = {
        "id": "reg",
        "appId": APP,
        "keyCredentials": [
            secret("k-ours", key=mine, customKeyIdentifier=ours),
            secret("k-ours-too", key=mine, customKeyIdentifier=None),
            secret("k-1", key=another, customKeyIdentifier=ours),
            secret("k-2", key=pem, customKeyIdentifier=ours),
            secret("k-3", type="Symmetric", customKeyIdentifier=ours),
        ],
        "passwordCredentials": [],
    }
    t.sp["keyCredentials"] = [secret("k-4", key=another, customKeyIdentifier=ours)]
    status = look(db, alpha, t)
    assert signs(db) == [("certificate", f"k-{n}") for n in (1, 2, 3, 4)]
    assert status["registration"] == status["credentials"] == "read"
    [row] = [r for r in own_app.open_signs(db) if r["subject"] == "k-1"]
    assert json.loads(row["detail"])["thumbprint"] == own_app.certificate_thumbprint(another) != ours
    assert another not in row["detail"]


@pytest.mark.parametrize("refused", [False, True])
def test_a_certificate_microsoft_doesnt_give_is_unknown(db, alpha, ours, refused):
    t = Tenant()
    t.sp["keyCredentials"] = [secret("k", customKeyIdentifier=ours)]
    t.sp["passwordCredentials"] = [secret()]
    if refused:
        t.fails = {"/servicePrincipals/sp-us": (403, {"error": {"code": "Authorization_RequestDenied", "message": ""}})}
    assert look(db, alpha, t)["credentials"] == "failed"
    assert signs(db) == [("secret", "s-1")]


def test_a_certificate_in_every_form_microsoft_gives():
    made = certs.generate_certificate("Test")
    pem, der = made.cert_pem.encode(), certs.cert_der(made.cert_pem)
    for form in (der, pem, pem.replace(b"\n", b"\r\n")):
        assert own_app.certificate_thumbprint(base64.b64encode(form).decode()) == made.thumbprint
    version = der.index(b"\xa0\x03\x02\x01\x02") + 4
    odd = der[:version] + b"\x01" + der[version + 1 :]  # says it's version 2, which the library won't read
    for other in (
        None,
        "",
        5,
        "not base64!",
        *(base64.b64encode(b).decode() for b in (pem + pem, der + b"x", b"x", odd)),
    ):
        assert own_app.certificate_thumbprint(other) is None


def test_no_key_is_ever_asked_for_or_stored(db, alpha):
    t = Tenant()
    t.sp["passwordCredentials"] = [secret(hint="abc", secretText="HUNTER2")]
    look(db, alpha, t)
    asked = [parse_qs(p.query).get("$select", [""])[0] for p in t.asked if p.path.endswith("/servicePrincipals")]
    assert asked and "key" not in {f for a in asked for f in a.split(",")}
    [row] = own_app.open_signs(db)
    assert "HUNTER2" not in row["detail"] and "abc" not in row["detail"]


def test_one_taken_away_is_gone_and_one_put_back_is_news(db, alpha):
    t = Tenant()
    _secret(t)
    look(db, alpha, t)
    assert len(told(db)) == 1
    t.sp["passwordCredentials"] = []
    look(db, alpha, t)
    assert signs(db) == []
    _secret(t)
    look(db, alpha, t)
    assert signs(db) == [("secret", "s-1")] and len(told(db, NOW + timedelta(days=2))) == 1


def test_one_that_couldnt_be_read_isnt_gone(db, alpha):
    t = Tenant()
    _secret(t)
    look(db, alpha, t)
    t.fails = {"/servicePrincipals": (403, {"error": {"code": "Authorization_RequestDenied", "message": "no"}})}
    assert look(db, alpha, t)["credentials"] == "refused"
    assert signs(db) == [("secret", "s-1")]


def test_a_known_secret_is_quiet_until_its_dates_change(db, alpha):
    t = Tenant()
    _secret(t)
    _secret_used(t)
    look(db, alpha, t)
    for row in own_app.open_signs(db):
        own_app.know(db, row["id"], "admin", "ours")
    look(db, alpha, t)
    assert signs(db) == []
    t.sp["passwordCredentials"] = [secret(startDateTime=when(0))]
    look(db, alpha, t)
    assert signs(db) == [("secret", "s-1")]


@pytest.mark.parametrize(
    ("how", "kind"), [("clientSecret", "secret_used"), ("federatedIdentityCredential", "federated_used")]
)
def test_saying_what_a_nameless_one_was_covers_no_later_one(db, alpha, how, kind):
    """Microsoft doesn't always say which secret it was: another one would look just the same."""

    def used(hours):
        more = {"clientCredentialType": how, "servicePrincipalCredentialKeyId": None}
        return sign_in(OTHERS, hours, **more)

    known_address(db)
    t = Tenant()
    t.sign_ins = [used(5), used(4)]
    look(db, alpha, t)
    [row] = own_app.open_signs(db)
    assert row["kind"] == kind and row["subject"] in own_app.NAMELESS and len(told(db)) == 1
    own_app.know(db, row["id"], "admin", "ours")
    look(db, alpha, t)  # which reads the same sign-ins again
    assert signs(db) == [] and told(db) == []
    t.sign_ins.append(used(1))
    look(db, alpha, t)
    assert signs(db) == [(kind, row["subject"])] and len(told(db, NOW + timedelta(days=60))) == 1


def test_a_nameless_credential_is_asked_about_each_night(db, alpha):
    t = Tenant()
    t.sp["passwordCredentials"] = [secret(None)]
    look(db, alpha, t)
    [row] = own_app.open_signs(db)
    assert row["subject"] in own_app.NAMELESS
    own_app.know(db, row["id"], "admin", "ours")
    look(db, alpha, t)
    assert signs(db) == [("secret", row["subject"])]


def test_what_is_known_in_one_client_still_counts_in_another(db, two_tenants):
    t = Tenant()
    _secret(t)
    for tenant_id in two_tenants:
        look(db, tenant_id, t)
    own_app.know(db, own_app.open_signs(db)[0]["id"], "admin", "ours")
    assert len(signs(db)) == 1


# -- Which sign-ins were ours -----------------------------------------------------------------------------------


def test_a_certificate_just_replaced_is_ours_for_a_while(db, alpha, connection_id, ours):
    known_address(db)
    db.execute(
        "UPDATE app_connections SET old_thumbprint = ?, switched_at = ? WHERE id = ?",
        (FOREIGN, when(10), connection_id),
    )
    t = Tenant()
    t.sign_ins = [sign_in(hours=9, servicePrincipalCredentialThumbprint=FOREIGN)]
    look(db, alpha, t)
    assert signs(db) == []
    t.sign_ins = [sign_in(hours=7, servicePrincipalCredentialThumbprint=FOREIGN)]  # three hours after
    look(db, alpha, t)
    [row] = own_app.open_signs(db)
    assert (row["kind"], "its old certificate" in own_app.what(row)) == ("certificate_used", True)


def test_a_sign_in_with_one_of_our_tokens_proves_the_address(db, alpha):
    t = Tenant()
    mine = sign_in(OURS, 3)
    t.sign_ins = [mine, sign_in(OTHERS, 2)]
    token_ids.note(_token(mine["id"]))
    token_ids.keep(db)
    status = look(db, alpha, t)
    assert status["ours"] == 1
    assert own_app.our_addresses(db, NOW) == {OURS: False}
    assert signs(db) == [("address", OTHERS)]


def test_without_a_known_address_nothing_is_a_sign_or_a_guess(db, alpha):
    t = Tenant()
    t.sign_ins = [sign_in(OURS, h) for h in range(1, 30)] + [sign_in(OTHERS, 2)]
    status = look(db, alpha, t)
    assert signs(db) == [] and set(status["unsettled"]) == {OURS, OTHERS}
    seen = own_app.overview(db, [store.get_tenant(db, alpha)]).unsettled
    assert [(a["address"], a["clients"], a["count"]) for a in seen] == [(OTHERS, 1, 1), (OURS, 1, 29)]


def test_sign_ins_read_twice_are_counted_once(db, alpha):
    t = Tenant()
    t.sign_ins = [sign_in(OURS, h) for h in (1, 2, 3)]
    look(db, alpha, t)
    assert look(db, alpha, t)["unsettled"][OURS]["count"] == 3


def test_an_address_waiting_is_judged_once_ours_is_known(db, alpha):
    t = Tenant()
    t.sign_ins = [sign_in(OTHERS, 2)]
    look(db, alpha, t)
    known_address(db)
    t.sign_ins = []
    look(db, alpha, t)
    assert signs(db) == [("address", OTHERS)]


def test_a_failed_or_someone_elses_sign_in_is_left_out(db, alpha):
    known_address(db)
    t = Tenant()
    t.sign_ins = [
        sign_in(OTHERS, status={"errorCode": 7000215}),
        sign_in(OTHERS, appId="someone-else"),
        sign_in(OTHERS, signInEventTypes=["interactiveUser"]),
    ]
    assert look(db, alpha, t)["count"] == 0 and signs(db) == []


def test_an_ipv6_address_is_its_network(db, alpha):
    known_address(db, own_app.network("2001:db8:1:2::5"))
    t = Tenant()
    t.sign_ins = [sign_in("2001:db8:1:2:aaaa::9"), sign_in("2001:db8:1:3::5")]
    look(db, alpha, t)
    assert signs(db) == [("address", "2001:db8:1:3::/64")]


def test_many_new_addresses_in_a_client_are_one_alert(db, alpha):
    known_address(db)
    t = Tenant()
    t.sign_ins = [sign_in(f"198.51.100.{n}") for n in range(1, 41)]
    look(db, alpha, t)
    [alert] = told(db)
    assert "40 addresses" in alert.subject and "37 more" in alert.detail


def test_the_same_address_in_every_client_is_one_alert(db, two_tenants):
    known_address(db)
    t = Tenant()
    t.sign_ins = [sign_in(OTHERS)]
    for tenant_id in two_tenants:
        look(db, tenant_id, t)
        told(db)
    assert len(signs(db)) == 2
    assert db.execute("SELECT COUNT(*) FROM own_app_signs WHERE told_at IS NULL").fetchone()[0] == 0


# -- When it couldn't look ------------------------------------------------------------------------------------------

NO_P1 = (
    403,
    {"error": {"code": "Authentication_RequestFromNonPremiumTenantOrB2CTenant", "message": "needs a premium license"}},
)
REFUSED = (403, {"error": {"code": "Authorization_RequestDenied", "message": "Insufficient privileges"}})


@pytest.mark.parametrize(
    ("fails", "column", "said"),
    [
        ({"/signIns": NO_P1}, "sign_ins", "Entra ID P1"),
        ({"/signIns": REFUSED}, "sign_ins", "refused"),
        ({"/servicePrincipals": REFUSED}, "who", "refused"),
        ({"/servicePrincipals": (400, {"error": {"code": "x", "message": "y"}})}, "who", "Couldn't be read"),
    ],
)
def test_what_couldnt_be_read_is_never_nothing_found(db, alpha, fails, column, said):
    t = Tenant()
    t.fails = fails
    look(db, alpha, t)
    o = own_app.overview(db, [store.get_tenant(db, alpha)])
    assert said in getattr(o.clients[0], column)
    assert o.clients[0].state != own_app.CLEAR and "Nothing unexpected in your" not in o.sentence


def test_an_answer_without_the_lists_isnt_an_empty_one(db, alpha):
    t = Tenant()
    del t.sp["passwordCredentials"]
    assert look(db, alpha, t)["credentials"] == "failed"


def test_a_log_cut_short_says_so(db, alpha):
    t = Tenant()
    more = {"value": [sign_in()], "@odata.nextLink": f"{BETA}/auditLogs/signIns?$skiptoken=1&$filter=x"}
    t.fails = {"/signIns": (200, more)}
    known_address(db)
    assert look(db, alpha, t)["sign_ins"] == "partly"
    [client] = own_app.overview(db, [store.get_tenant(db, alpha)]).clients
    assert client.state == own_app.LIMITED and "partly" in client.sign_ins


def test_a_client_never_or_long_ago_looked_at_isnt_clear(db, alpha):
    tenant = [store.get_tenant(db, alpha)]
    assert own_app.overview(db, tenant).clients[0].state == own_app.UNKNOWN
    look(db, alpha, Tenant())
    late = datetime.now(UTC) + timedelta(days=3)
    assert own_app.overview(db, tenant, late).clients[0].state == own_app.UNKNOWN


def test_the_next_look_carries_on_from_the_last(db, alpha):
    t = Tenant()
    first = look(db, alpha, t)
    t.asked.clear()
    second = look(db, alpha, t)
    asked = next(parse_qs(p.query)["$filter"][0] for p in t.asked if p.path.endswith("/signIns"))
    since = datetime.fromisoformat(re.search(r"ge (\S+)", asked).group(1))
    assert since > NOW - timedelta(hours=13) and second["from"] == first["from"]


def test_the_defender_app_is_looked_at_once_approved(db, alpha):
    """What it asked for is fine; anything else it was given is a sign, as for the main app."""
    app_id = "33333333-4444-5555-6666-777777777777"
    connection = db.execute(
        "INSERT INTO app_connections (name, client_id, thumbprint, kind, cert_pem, key_enc, not_after, created_at)"
        " VALUES ('Defender', ?, ?, 'defender', 'x', 'x', 'x', 'x')",
        (app_id, "AB" * 20),
    ).lastrowid
    db.execute(
        "INSERT INTO defender_approvals (tenant_id, connection_id, created_at) VALUES (?, ?, 'x')", (alpha, connection)
    )
    tenant = store.get_tenant(db, alpha)
    assert app_id not in [a.client_id for a in own_app.apps_for(db, tenant)]
    db.execute("UPDATE defender_approvals SET consented_at = 'x'")
    assert [(a.client_id, a.kind) for a in own_app.apps_for(db, tenant)][1:] == [(app_id, store.DEFENDER)]

    class Both(Tenant):
        def answer(self, request):
            path = urlsplit(request.url).path
            if path.endswith("/appRoleAssignments"):
                rows = [{"resourceId": "mde", "appRoleId": n} for n in ("Machine.Read.All", "Machine.Isolate")]
            elif path.endswith("/servicePrincipals/mde"):
                roles = [{"id": n, "value": n} for n in ("Machine.Read.All", "Machine.Isolate")]
                return 200, {}, json.dumps({"appId": DEFENDER_APP_ID, "appRoles": roles})
            elif path.endswith("/roleAssignments"):
                rows = []
            else:
                self.sp["appId"] = app_id if app_id in unquote(request.url) else APP
                return super().answer(request)
            return 200, {}, json.dumps({"value": rows})

    look(db, alpha, Both())
    assert signs(db) == [("permission", "Defender Machine.Isolate")]


def test_only_a_client_with_a_connection_is_looked_at(db, alpha):
    db.execute("UPDATE tenants SET connection_id = NULL WHERE id = ?", (alpha,))
    assert own_app.apps_for(db, store.get_tenant(db, alpha)) == []


# -- Alerts ---------------------------------------------------------------------------------------------------------


def test_the_alert_goes_out_with_a_link_to_the_page(db, alpha):
    portal_alerts.look(db, NOW)  # notes where things stand
    t = Tenant()
    _secret(t)
    look(db, alpha, t)
    [item] = portal_alerts.look(db, NOW)
    assert item.severity == "critical"
    m = portal_alerts.message("https://portal.example", [item])
    assert m.link == "https://portal.example/admin/trouble/our-app"
    assert portal_alerts.look(db, NOW) == []


# -- The page -----------------------------------------------------------------------------------------------------


@pytest.fixture
def boss(client, db):
    make_user(db, "boss")
    login(client, "boss")
    return client


def test_the_page_leads_with_what_needs_explaining(boss, db, alpha):
    page = boss.get("/admin/trouble/our-app").get_data(as_text=True)
    assert "No client has been checked yet" in page
    t = Tenant()
    t.sp["passwordCredentials"] = [secret(displayName="<img src=x>")]
    t.registration = {"id": "r", "appId": APP, "keyCredentials": [], "passwordCredentials": []}
    t.sign_ins = [sign_in(OTHERS)]
    look(db, alpha, t)
    page = boss.get("/admin/trouble/our-app").get_data(as_text=True)
    assert "1 thing in 1 client needs explaining" in page and OTHERS in page
    assert "<img src=x>" not in page and "&lt;img" in page
    assert "App instance property lock" in page


def test_every_kind_of_sign_has_a_page(boss, db, alpha):
    for kind in own_app.KINDS:
        own_app.record(db, alpha, own_app.OurApp(APP, "main"), [own_app.Sign(kind, "x", {})], NOW)
    for row in own_app.open_signs(db):
        page = boss.get(f"/admin/trouble/our-app/{row['id']}")
        assert page.status_code == 200 and "What to do" in page.get_data(as_text=True)
        assert ("Revoke permission" in page.get_data(as_text=True)) == (row["kind"] == "permission")
    assert boss.get("/admin/trouble/our-app").status_code == 200
    assert boss.get("/admin/trouble/our-app/9999").status_code == 404


def test_saying_you_know_needs_a_reason_and_is_logged_without_it(boss, db, alpha):
    t = Tenant()
    _secret(t)
    look(db, alpha, t)
    url = f"/admin/trouble/our-app/{own_app.open_signs(db)[0]['id']}"
    boss.post(f"{url}/known", data={"note": "  "})
    assert signs(db)
    boss.post(f"{url}/known", data={"note": "our SOC, ticket 12"})
    assert signs(db) == []
    row = db.execute("SELECT * FROM audit_log WHERE action = 'own_app_sign_known'").fetchone()
    assert row["tenant_id"] == alpha and "ticket" not in row["detail"]
    assert "our SOC, ticket 12" in boss.get(url).get_data(as_text=True)


def test_naming_this_servers_address(boss, db):
    boss.post("/admin/trouble/our-app/address", data={"address": "nonsense"})
    assert own_app.our_addresses(db, NOW) == {}
    boss.post("/admin/trouble/our-app/address", data={"address": OURS})
    assert own_app.our_addresses(db, NOW) == {OURS: True}
    boss.post("/admin/trouble/our-app/address/forget", data={"address": OURS})
    assert own_app.our_addresses(db, NOW) == {}
    actions = {r[0] for r in db.execute("SELECT action FROM audit_log")}
    assert (
        {"own_app_address_confirmed", "own_app_address_forgotten"} <= actions <= actions | set(portal_alerts._ACTIONS)
    )


@pytest.mark.parametrize("role", ["analyst", "client"])
def test_only_administrators_open_it(app, db, role, alpha):
    make_user(db, "other", role=role, all_tenants=role != "client", tenants=(alpha,))
    c = app.test_client()
    login(c, "other")
    assert c.get("/admin/trouble/our-app").status_code in (403, 404)
    assert c.post("/admin/trouble/our-app/address", data={"address": OURS}).status_code in (403, 404)


def test_an_intruder_with_the_browser_cant_quieten_it(db, cfg, alpha):
    from tests.test_confirm_first import _app, _asked

    portal = _app(cfg, require_mfa="off")
    make_user(db, "boss")
    c = portal.test_client()
    login(c, "boss")
    look_at = Tenant()
    _secret(look_at)
    look(db, alpha, look_at)
    url = f"/admin/trouble/our-app/{own_app.open_signs(db)[0]['id']}/known"
    assert _asked(c.post(url, data={"note": "fine"}))
    assert _asked(c.post("/admin/trouble/our-app/address", data={"address": OTHERS}))
    assert _asked(c.post("/admin/trouble/our-app/address/forget", data={"address": OTHERS}))
    assert signs(db) and not own_app.our_addresses(db, NOW)
    c.post(url, data={"note": "fine", "confirm_password": PASSWORD})
    assert signs(db) == []
