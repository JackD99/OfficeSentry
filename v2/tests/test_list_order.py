"""Microsoft gives the same list in another order from one night to the next. That is never a change."""

from datetime import UTC, datetime, timedelta

from officesentry import overnight, state_history, store
from officesentry.ordering import in_order_of
from officesentry.reports import compare_people, data_reports, month_changes
from officesentry.reports.data_reports import Section
from tests.seed import seed_tenant

NOW = datetime.now(UTC)
WEEK_AGO = NOW - timedelta(days=7)


def turned(value):
    """The same data with every list of names or of things the other way round. Dates and numbers keep their place."""
    if isinstance(value, dict):
        return {k: turned(v) for k, v in value.items()}
    if isinstance(value, list):
        items = [turned(v) for v in value]
        same = all(isinstance(v, str) for v in items) or all(isinstance(v, dict) for v in items)
        return items[::-1] if same else items
    return value


def two_nights(db, tenant_id):
    """The same night collected twice, a fortnight apart. Returns the first one's runs."""
    seed_tenant(db, tenant_id)
    then = (NOW - timedelta(days=14)).strftime("%Y-%m-%dT%H:%M:%SZ")
    db.execute("UPDATE runs SET started_at = ?, finished_at = ?", (then, then))
    db.execute("UPDATE metrics SET captured_at = ?", (then,))
    first = {r["id"] for r in db.execute("SELECT id FROM runs")}
    seed_tenant(db, tenant_id)
    return first


def turn_first_night(monkeypatch, first, change=turned):
    real = state_history.objects_of

    def read(conn, run_id, kind):
        rows = real(conn, run_id, kind)
        return [change(r) for r in rows] if run_id in first else rows

    monkeypatch.setattr(state_history, "objects_of", read)


def changes(db, tenant_id):
    found = month_changes.build(db, store.get_tenant(db, tenant_id), 7, NOW)
    assert found.has_baseline and sum(not r.note for r in found.reports) > 50
    return {(r.key, s.title, c.kind, c.subject, c.detail) for r in found.reports for s in r.sections for c in s.changes}


def test_no_report_takes_another_order_for_a_change(db, two_tenants, monkeypatch):
    alpha, _ = two_tenants
    first = two_nights(db, alpha)
    already = changes(db, alpha)
    turn_first_night(monkeypatch, first)
    assert changes(db, alpha) == already


def test_a_method_taken_away_is_still_a_change(db, two_tenants, monkeypatch):
    alpha, _ = two_tenants
    first = two_nights(db, alpha)
    already = changes(db, alpha)

    def one_more(o):
        methods = o.get("methodsRegistered")
        return o | {"methodsRegistered": ["fido2", *methods[::-1]]} if methods else o

    turn_first_night(monkeypatch, first, one_more)
    new = {c for c in changes(db, alpha) - already if c[0] == "auth-methods"}
    assert new and all("Methods: " in c[4] for c in new if c[1] == "Sign-in methods by person")


def test_a_person_then_and_now_differs_only_in_what_changed(db, two_tenants, monkeypatch):
    alpha, _ = two_tenants
    first = two_nights(db, alpha)
    tenant = store.get_tenant(db, alpha)

    def said():
        found = compare_people.one_person(db, tenant, "u1", WEEK_AGO.date(), WEEK_AGO, lambda key: True, NOW)
        return [(g.key, r.label, r.a, r.b) for g in found.groups for r in g.rows]

    already = said()
    turn_first_night(monkeypatch, first)
    assert said() == already


def test_a_list_cell_is_compared_whatever_its_order():
    def table(*methods, note=""):
        section = Section("People", ["Account", "Methods", "Note"])
        section.add(["ann@x.com", list(methods), note])
        section.rows = [[data_reports._cell(v) for v in r] for r in section.rows]
        return section

    then = table("Text message", "Authenticator app")
    assert month_changes.compare_sections(then, table("Authenticator app", "Text message")).changes == []
    for now in (table("Authenticator app"), table("Authenticator app", "Passkey")):
        [change] = month_changes.compare_sections(then, now).changes
        assert [c for c, _, _ in change.diffs] == ["Methods"]


def test_only_names_and_things_are_put_in_order():
    assert in_order_of({"a": ["x", "y"]}, {"a": ["y", "x"]}) == {"a": ["y", "x"]}
    assert in_order_of([{"n": ["x", "y"]}, {"n": []}], [{"n": []}, {"n": ["y", "x"]}]) == [{"n": []}, {"n": ["y", "x"]}]
    for then, now in (
        ([1, 2], [2, 1]),
        (["x", "y"], ["x", "z"]),
        (["x", "x", "y"], ["x", "y", "y"]),
        ([[1], [2]], [[2], [1]]),
    ):
        assert in_order_of(then, now) == then


def test_overnight_takes_no_other_order_for_a_change():
    rule = {"displayName": "Invoices", "isEnabled": True, "conditions": {"bodyContains": ["invoice", "payment"]}}
    follower = overnight._Follower(overnight.Watch("rule", overnight.as_it_is))
    noticed = []
    changed = rule | {"conditions": {"bodyContains": ["payment", "refund"]}}
    for day, made in enumerate((rule, turned(rule), changed)):
        held = {"rule": {"r": made}}
        noticed.append(list(follower.take(overnight.Night(f"2026-10-0{day + 1}T03:00:00Z", False, held, held))))
    assert noticed[0] == noticed[1] == []
    assert [n.now for n in noticed[2]] == [changed]
