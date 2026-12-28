"""AI tools and agents (``ai_tools.py``, ``reports/ai_tools.py``): which tools people connected or have installed, what
each reaches, the numbers that open who and what is behind them, and marking one as allowed for a client."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from html import unescape

import pytest

from officesentry import ai_tools, known_apps, store
from officesentry.collectors.detected_apps import _owned
from officesentry.reports import ai_tools as made
from officesentry.reports import answers, data_reports, precomputed, views
from officesentry.snapshot import TenantSnapshot
from tests import graphdata as gd
from tests import trustdata
from tests.conftest import login, make_user
from tests.seed import seed_tenant
from tests.test_answers_devices import assert_opens

CHATGPT, CHATGPT_TOO = "e0476654-c1d5-430b-ab80-70cbd947616a", "d7d750ad-8671-4e5f-8d14-b45b451220dc"
CLAUDE, CLAUDE_SERVER = "08ad6f98-a4f8-4635-bb8d-f1a3044760f0", "07c030f6-5743-41b7-ba00-0a6e85f37c17"
OTTER = "7caa06af-66c7-4db4-95c6-aedae793935a"
FIREFLIES = next(a.app_id for a in known_apps.APPS if a.name == "Fireflies.ai")


def _sp(sid: str, app_id: str, name: str, enabled=True) -> dict:
    return {
        "id": sid,
        "appId": app_id,
        "displayName": name,
        "appOwnerOrganizationId": "maker",
        "servicePrincipalType": "Application",
        "accountEnabled": enabled,
        "passwordCredentials": [],
        "keyCredentials": [],
    }


def _grant(gid: str, sid: str, scope: str, who: str | None = None, resource="sp-graph") -> dict:
    kind = {"consentType": "Principal", "principalId": who} if who else {"consentType": "AllPrincipals"}
    return {"id": gid, "clientId": sid, "resourceId": resource, "scope": scope, **kind}


APPS = [
    _sp("ai-chat", CHATGPT, "ChatGPT"),
    _sp("ai-chat-2", CHATGPT_TOO.upper(), "Renamed by somebody"),
    _sp("ai-claude", CLAUDE, "Claude"),
    _sp("ai-claude-server", CLAUDE_SERVER, "Claude server"),
    _sp("ai-otter", OTTER, "Otter.ai"),
    _sp("ai-fire", FIREFLIES, "Fireflies", enabled=False),
    _sp("not-ai", "11111111-2222-3333-4444-555555555555", "ChatGPT for everyone"),  # only the name says so
]
GRANTS = [
    _grant("ag1", "ai-chat", "openid Mail.Read Files.Read.All", "u1"),
    _grant("ag2", "ai-chat", "openid Mail.Read", "u2"),
    _grant("ag3", "ai-chat-2", "Calendars.Read", "u1"),
    _grant("ag4", "ai-claude", "Sites.Read.All User.Read"),
    _grant("ag5", "ai-claude", "access_as_user", "u3", resource="ai-claude-server"),  # its own app, not the client's
    _grant("ag6", "ai-otter", "openid profile email User.Read", "u2"),
    _grant("ag7", "ai-fire", "Mail.Read", "u1"),
    _grant("ag8", "not-ai", "Mail.Read", "u1"),
]
INSTALLED = [
    trustdata._app("ai1", "ChatGPT", "1.2025.100", 2, "OpenAI"),
    trustdata._app("ai2", "ChatGPT", "1.2025.90", 1, "OpenAI"),
    trustdata._app("ai3", "Ollama version 0.5.1", "0.5.1", 1),
    trustdata._app("ai4", "Gemini 2", "2.9.1", 3, "MacPaw"),
]


def _on(device: str, name: str, user: str) -> dict:
    return {"id": device, "deviceName": name, "userPrincipalName": user, "managedDeviceOwnerType": "company"}


ANN, BOB = _on("md1", "LAPTOP-ANN", "ann@x.com"), _on("md2", "LAPTOP-BOB", "bob@x.com")
ON = {"ai1": [ANN, BOB], "ai2": [ANN], "ai3": [BOB]}


@pytest.fixture
def connected(monkeypatch):
    monkeypatch.setattr(gd, "SERVICE_PRINCIPALS", gd.SERVICE_PRINCIPALS + APPS)
    monkeypatch.setattr(gd, "DELEGATED_GRANTS", gd.DELEGATED_GRANTS + GRANTS)
    monkeypatch.setattr(gd, "APP_SIGN_INS", gd.APP_SIGN_INS + [gd._activity(CHATGPT, delegatedClient=2)])


@pytest.fixture
def alpha(db, two_tenants, connected):
    seed_tenant(db, two_tenants[0], detected_apps=INSTALLED, on_devices=ON)
    return two_tenants[0]


def _build(db, tenant_id, **more):
    more.setdefault("opens", data_reports.everything)
    return data_reports.build(db, store.get_tenant(db, tenant_id), made.KEY, **more)


def _rows(report, title) -> dict:
    s = next(s for s in report.sections if s.title == title)
    return {k: dict(zip(s.columns, r, strict=True)) for k, r in zip(s.keys, s.rows, strict=True)}


def _flags(report) -> dict:
    s = report.sections[0]
    return dict(zip(s.keys, s.flags, strict=True))


def test_what_a_permission_reaches():
    assert ai_tools.reached(["openid", "User.Read", "offline_access"]) == []
    assert ai_tools.reached(["Sites.Read.All", "IMAP.AccessAsUser.All", "Files.Read"]) == ["Email", "Files"]
    assert ai_tools.reached(["User.Read.All"]) == ["People and groups"]
    assert ai_tools.reached(["Something.New"]) == ["Something.New"]  # never dropped


@pytest.mark.parametrize(
    ("name", "publisher", "tool"),
    [
        ("ChatGPT", "OpenAI", "ChatGPT"),
        ("chatgpt (User)", None, "ChatGPT"),
        ("Claude 1.0.2", "Anthropic, PBC", "Claude"),
        ("Claude", "Claude's Bakery", None),
        ("OpenAI.Codex", "", "ChatGPT"),
        ("Codex", "", None),
        ("Codex", "OpenAI OpCo, LLC", "Codex"),
        ("Gemini 2", "MacPaw", None),
        ("Gemini", "MacPaw", None),
        ("Gemini", "Google LLC", "Gemini"),
        ("LM Studio 0.3.5 (x64)", "", "LM Studio"),
        ("ChatGPT helper by somebody", "OpenAI", None),
        (None, None, None),
    ],
)
def test_installed_names_are_matched_whole(name, publisher, tool):
    assert ai_tools.on_device(name, publisher) == tool


def test_each_tool_once_with_what_it_reaches_and_who_approved_it(db, alpha):
    report = _build(db, alpha)
    assert not report.unavailable and not report.notes
    tools = _rows(report, made.TOOLS)
    assert set(tools) == {"ChatGPT", "Claude", "Otter.ai", "Fireflies.ai", "Ollama"}
    chat = tools["ChatGPT"]
    assert (chat["Access"], chat["Can reach"], chat["People"], chat["Devices"]) == (
        made.DATA,
        "Email, Files, Calendar",
        "2",
        "2",
    )
    assert chat["Approved by"] == made.THEMSELVES and chat["Decision"] == made.UNDECIDED
    assert re.fullmatch(r"\d{4}-\d\d-\d\d", chat["Last used"])
    claude = tools["Claude"]
    assert (claude["Can reach"], claude["People"], claude["Approved by"]) == ("Files", made.EVERYONE, made.ADMIN)
    assert claude["Last used"] == made.NEVER_SEEN
    assert tools["Otter.ai"]["Access"] == made.SIGNS_IN and tools["Otter.ai"]["Can reach"] == ""
    assert (tools["Fireflies.ai"]["Access"], tools["Fireflies.ai"]["Decision"]) == (made.OFF, "")
    assert (tools["Ollama"]["Access"], tools["Ollama"]["Devices"]) == (made.DEVICES_ONLY, "1")
    assert _flags(report) == {
        "ChatGPT": "medium",
        "Claude": "medium",
        "Otter.ai": "low",
        "Ollama": "low",
        "Fireflies.ai": None,
    }
    assert "can't be seen" in report.sections[0].intro and "can't be seen" in report.footnote


def _opened(report, href: str) -> list[list]:
    """The rows an address of this report's page leaves in the table it goes to."""
    address, _, anchor = href.partition("#")
    query = address.partition("?")[2]
    tables = views.table_views(report, views.View.parse(query), "")
    return [cells for cells, _ in next(t for t in tables if views.anchor(t.slug) == anchor).rows]


def test_every_number_opens_the_people_or_devices_behind_it(db, alpha):
    report = _build(db, alpha)
    checked = 0
    for tool, row in _rows(report, made.TOOLS).items():
        for column in ("People", "Devices"):
            said = row[column]
            if said in ("0", ""):
                assert not getattr(said, "page_href", "")
                continue
            rows = _opened(report, said.page_href)
            assert {str(r[1]) for r in rows} == {tool}, said.page_href
            if said == made.EVERYONE:
                assert made.EVERYONE in [str(r[0]) for r in rows]
            else:
                assert len({str(r[0]) for r in rows}) == int(said)
            checked += 1
    assert checked == 6
    links = views.headline_links(report)["tiles"]
    values = [t.value for t in report.tiles]
    assert values == [2, 4, 2, 2]
    for tile, href in zip(report.tiles, links, strict=True):
        rows = _opened(report, href)
        assert len({str(r[0]) for r in rows}) == tile.value, tile.label
        assert len(rows) == tile.value or tile.rows.by, tile.label


def test_the_devices_name_who_has_them_and_open_their_pages(db, alpha):
    rows = _rows(_build(db, alpha), made.ON_DEVICES)
    assert set(rows) == {"md1|ChatGPT", "md2|ChatGPT", "md2|Ollama"}
    ann = rows["md1|ChatGPT"]
    assert (ann["Device"], ann["Person"], ann["Version"]) == ("LAPTOP-ANN", "ann@x.com", "1.2025.100, 1.2025.90")
    assert ann["Device"].page_href.startswith(f"/tenants/{alpha}/devices/")


@pytest.mark.parametrize("before_2_29", [False, True])
def test_a_device_the_company_doesnt_own_is_only_counted(db, two_tenants, connected, monkeypatch, before_2_29):
    """Personal, or with no owner known; and in a collection from before 2.29, which named every device."""
    hers, unknown = ANN | {"managedDeviceOwnerType": "personal"}, _on("md9", "SOMEBODYS-PC", "x@x.com")
    unknown.pop("managedDeviceOwnerType")
    seed_tenant(
        db, two_tenants[0], detected_apps=INSTALLED, on_devices={"ai1": [hers, unknown, BOB], "ai2": [hers], "ai3": []}
    )
    snap = TenantSnapshot(db, store.get_tenant(db, two_tenants[0]))
    stored = str(snap.objects("detected_apps", "ai_tool_devices"))
    assert "LAPTOP-BOB" in stored and "LAPTOP-ANN" not in stored and "SOMEBODYS-PC" not in stored
    if before_2_29:
        named = [{"id": d["id"], "name": d["deviceName"], "user": d["userPrincipalName"]} for d in (hers, unknown, BOB)]
        rows = {"ai1": {"on": named}, "ai2": {"on": named[:1]}, "ai3": {"on": []}}
        old = [{"_id": i, **r} for i, r in rows.items()]
        listed = [{**d, "managedDeviceOwnerType": "personal"} if d["_id"] == "md1" else d for d in _devices(snap)]
        real = TenantSnapshot.objects
        said = {"ai_tool_devices": old, "managed_device": listed}
        monkeypatch.setattr(TenantSnapshot, "objects", lambda s, c, k: said[k] if k in said else real(s, c, k))
    report = _build(db, two_tenants[0])
    assert set(_rows(report, made.ON_DEVICES)) == {"md2|ChatGPT"}
    assert _rows(report, made.TOOLS)["ChatGPT"]["Devices"] == "1, and 2 not named"
    assert "SOMEBODYS-PC" not in str([s.rows for s in report.sections])


@pytest.mark.parametrize(
    ("said", "listed", "company"),
    [
        (None, "company", True),  # Microsoft leaves it out of this answer: the nightly list of devices knows
        ("unknown", "company", True),
        ("company", None, True),  # enrolled since the list was read
        ("company", "unknown", True),
        ("company", "personal", False),
        ("personal", "company", False),
        (None, "personal", False),
        ("unknown", "unknown", False),
        (None, None, False),
    ],
)
def test_who_owns_a_device_with_an_ai_tool(said, listed, company):
    row = {"managedDeviceOwnerType": listed} if listed else None
    assert _owned({"managedDeviceOwnerType": said}, row) is company


def test_the_owner_comes_from_the_list_of_devices_when_the_answer_leaves_it_out(db, two_tenants, connected):
    ann = {k: v for k, v in ANN.items() if k != "managedDeviceOwnerType"}
    stranger = {"id": "md9", "deviceName": "SOMEBODYS-PC", "userPrincipalName": "x@x.com"}
    seed_tenant(db, two_tenants[0], detected_apps=INSTALLED, on_devices=ON | {"ai1": [ann, stranger], "ai2": []})
    report = _build(db, two_tenants[0])
    assert "md1|ChatGPT" in _rows(report, made.ON_DEVICES)
    assert _rows(report, made.TOOLS)["ChatGPT"]["Devices"] == "1, and 1 not named"


def _devices(snap) -> list[dict]:
    return snap.objects("devices", "managed_device")


def test_an_allowed_tool_is_flagged_again_once_it_reaches_more(db, alpha, monkeypatch):
    tools = {t.name: t for t in ai_tools.tools(TenantSnapshot(db, store.get_tenant(db, alpha)))}
    ai_tools.allow(db, alpha, tools["ChatGPT"], "engineer")
    ai_tools.allow(db, alpha, tools["Claude"], "engineer")
    report = _build(db, alpha)
    assert _flags(report)["ChatGPT"] is None and _rows(report, made.TOOLS)["ChatGPT"]["Decision"] == made.ALLOWED
    assert made.SINCE_ALLOWED not in report.sections[0].columns
    assert report.tiles[1].value == 2  # Otter.ai and Ollama

    more = [*gd.DELEGATED_GRANTS, _grant("ag9", "ai-chat", "Chat.Read", "u2")]
    monkeypatch.setattr(gd, "DELEGATED_GRANTS", more)
    seed_tenant(db, alpha, detected_apps=INSTALLED, on_devices=ON)
    report = _build(db, alpha)
    row = _rows(report, made.TOOLS)["ChatGPT"]
    assert (row["Decision"], row[made.SINCE_ALLOWED]) == (made.MORE, "Teams messages")
    assert _flags(report)["ChatGPT"] == "medium" and _flags(report)["Claude"] is None


def test_working_with_nobody_signed_in_is_more_than_was_allowed_and_is_high(db, two_tenants, connected, monkeypatch):
    alpha = two_tenants[0]
    seed_tenant(db, alpha)
    tools = {t.name: t for t in ai_tools.tools(TenantSnapshot(db, store.get_tenant(db, alpha)))}
    ai_tools.allow(db, alpha, tools["ChatGPT"], "engineer")
    on_its_own = {"id": "ara9", "resourceId": "sp-graph", "resourceDisplayName": "Microsoft Graph"}
    held = {**gd.APP_ROLE_ASSIGNMENTS, "ai-chat": [{**on_its_own, "appRoleId": "r-mailread"}]}
    monkeypatch.setattr(gd, "APP_ROLE_ASSIGNMENTS", held)
    seed_tenant(db, alpha)
    report = _build(db, alpha)
    row = _rows(report, made.TOOLS)["ChatGPT"]
    assert row[made.SINCE_ALLOWED] == "Email, on its own" and row["People"] == made.EVERYONE
    assert _flags(report)["ChatGPT"] == "high"


def test_one_allowed_on_its_own_for_one_thing_is_flagged_when_that_becomes_another():
    tool = ai_tools.Tool("ChatGPT", connected=True, on=True, itself={"Calendars.Read"})
    tool.people["u1"] = ai_tools.Person("u1", {"Mail.Read"})
    tool.allowed = ai_tools.Allowed("engineer", "", frozenset(tool.covers))
    assert tool.is_allowed
    tool.itself.add("Mail.Read")  # everybody's email now, not only that person's
    assert tool.more == ["Email, on its own"]


def test_a_past_day_only_has_what_was_allowed_by_then(db, alpha):
    tools = {t.name: t for t in ai_tools.tools(TenantSnapshot(db, store.get_tenant(db, alpha)))}
    ai_tools.allow(db, alpha, tools["ChatGPT"], "engineer")
    ahead = (datetime.now(UTC) + timedelta(days=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
    db.execute("UPDATE allowed_ai_tools SET allowed_at = ?", (ahead,))
    past = _build(db, alpha, as_of=datetime.now(UTC) + timedelta(days=1))
    row = _rows(past, made.TOOLS)["ChatGPT"]
    assert row["Decision"] == made.UNDECIDED and not getattr(row["People"], "page_href", "")
    assert _rows(_build(db, alpha), made.TOOLS)["ChatGPT"]["Decision"] == made.ALLOWED


def test_what_could_not_be_read_is_not_known(db, two_tenants, connected):
    alpha, bravo = two_tenants
    seed_tenant(db, alpha, detected_apps=INSTALLED, on_devices={**ON, "ai2": 403, "ai3": 403})
    report = _build(db, alpha)
    tools = _rows(report, made.TOOLS)
    assert (tools["ChatGPT"]["Devices"], tools["Ollama"]["Devices"]) == ("2 or more", made.NOT_KNOWN)
    assert report.tiles[-1].value == "2 or more" and any("list of devices is short" in n for n in report.notes)
    # Read by a version of Office Sentry that didn't ask which devices.
    seed_tenant(db, bravo, detected_apps=[], app_sign_ins=[])
    db.execute(
        "DELETE FROM objects WHERE kind = 'detected_app_status'"
        " AND run_id IN (SELECT id FROM runs WHERE tenant_id = ?)",
        (bravo,),
    )
    report = _build(db, bravo)
    assert _rows(report, made.TOOLS)["ChatGPT"]["Devices"] == made.NOT_KNOWN
    assert len(report.tiles) == 3 and any("isn't known yet" in n for n in report.notes)


def test_nothing_found_says_what_can_not_be_seen(db, two_tenants):
    seed_tenant(db, two_tenants[0])
    report = _build(db, two_tenants[0])
    assert not report.sections[0].rows and "can't be seen" in report.sections[0].empty
    said = answers.build(db, store.get_tenant(db, two_tenants[0]), made.KEY, opens=data_reports.everything).answer
    assert said.text.startswith("No AI tool Office Sentry recognises can reach the organisation's data.")
    assert "used in a browser" in said.text


def test_never_collected_is_unavailable(db, two_tenants):
    assert "haven't been collected" in _build(db, two_tenants[0]).unavailable


def test_the_answer_names_the_tools_and_opens_them(db, alpha):
    tenant = store.get_tenant(db, alpha)
    build = lambda: answers.build(db, tenant, made.KEY, opens=data_reports.everything)  # noqa: E731
    report = build()
    assert report.answer.text.startswith(
        "ChatGPT and Claude can reach the organisation's data, and aren't marked as allowed."
    )
    assert_opens(report)
    tools = {t.name: t for t in ai_tools.tools(TenantSnapshot(db, tenant))}
    ai_tools.allow(db, alpha, tools["ChatGPT"], "engineer")
    report = build()
    assert "organisation's data. Claude isn't marked as allowed." in report.answer.text
    assert_opens(report)
    ai_tools.allow(db, alpha, tools["Claude"], "engineer")
    assert "and are marked as allowed" in build().answer.text


# -- On the page ----------------------------------------------------------------------------------------------------


def _text(resp) -> str:
    assert resp.status_code == 200
    return unescape(resp.get_data(as_text=True))


def _post(client, tenant_id, tool="ChatGPT", op="allow", query=""):
    return client.post(f"/tenants/{tenant_id}/ai-tools{query}", data={"tool": tool, "op": op})


def test_an_engineer_allows_a_tool_and_takes_it_back(client, db, alpha):
    make_user(db, "engineer")
    login(client, "engineer")
    page = _text(client.get(f"/tenants/{alpha}/data/ai-tools"))
    assert 'value="allow"' in page and 'value="undo"' not in page and "AI agents" in page
    keep = "?sort=ai-tools%2Ftool%3Aasc"
    resp = _post(client, alpha, query=keep)
    assert resp.status_code == 302 and resp.location.endswith(f"/data/ai-tools{keep}#t-ai-tools")
    page = _text(client.get(f"/tenants/{alpha}/data/ai-tools"))
    assert 'value="undo"' in page and "By engineer" in page
    logged = db.execute("SELECT detail FROM audit_log WHERE action = 'ai_tool_allowed'").fetchall()
    assert [r["detail"] for r in logged] == ["ChatGPT: Calendar; Email; Files"]
    assert _post(client, alpha, op="undo").status_code == 302
    assert not ai_tools.allowed(db, alpha)
    assert _post(client, alpha, op="undo").status_code == 404
    assert _post(client, alpha, tool="Made up").status_code == 404
    assert _post(client, alpha, op="else").status_code == 400
    today = datetime.now(UTC).date().isoformat()
    assert 'value="allow"' in _text(client.get(f"/tenants/{alpha}/data/ai-tools?on={today}"))


def test_a_client_sees_the_tools_but_can_not_decide_or_see_who_did(client, db, alpha, two_tenants, full_client_portal):
    tools = {t.name: t for t in ai_tools.tools(TenantSnapshot(db, store.get_tenant(db, alpha)))}
    ai_tools.allow(db, alpha, tools["ChatGPT"], "engineer-sam")
    make_user(db, "theirs", role="client", tenants=[alpha])
    login(client, "theirs")
    page = _text(client.get(f"/tenants/{alpha}/data/ai-tools"))
    assert "ChatGPT" in page and "engineer-sam" not in page and 'value="allow"' not in page
    assert _post(client, alpha).status_code == 403
    assert _post(client, two_tenants[1]).status_code in (403, 404)
    assert list(ai_tools.allowed(db, alpha)) == ["ChatGPT"]


def test_an_old_link_to_ai_agents_opens_them_on_this_page(client, db, alpha):
    make_user(db, "engineer")
    login(client, "engineer")
    resp = client.get(f"/tenants/{alpha}/data/agents")
    assert resp.status_code == 302 and resp.location.endswith("/data/ai-tools#part-agents")


def test_allowing_a_tool_makes_the_row_across_clients_out_of_date(db, alpha):
    tenant = store.get_tenant(db, alpha)
    rows = lambda: precomputed.Rows(db, "rollup:ai-tools", [tenant], datetime.now(UTC)).fingerprint(tenant)  # noqa: E731
    before = rows()
    tool = next(t for t in ai_tools.tools(TenantSnapshot(db, tenant)) if t.name == "Claude")
    ai_tools.allow(db, alpha, tool, "engineer")
    assert rows() != before
