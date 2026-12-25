"""Software weaknesses (2.10): Defender for Endpoint's API client, the collector and the report. Defender is simulated
at the HTTP level (``tests.weaknessdata``). Whatever Microsoft doesn't say must show as not known or not licensed,
never as nought."""

import copy
import json
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
import responses

from officesentry import clouds, defender_api, endpoints, ratelimit, store, weaknesses
from officesentry.reports import data_reports, month_changes, rollups, software_weaknesses
from officesentry.reports.data_reports import Many, Section
from tests import weaknessdata as wkd
from tests.conftest import login, make_user
from tests.seed import seed_tenant
from tests.test_collectors import SKUS

KEY = "software-weaknesses"
SUMMARY, UPDATES, ENDED = "In short", "Updates that close the most", "No longer supported"
ATTACKS, DEVICES = "Weaknesses with a known attack", "Every device"


def with_plan(plan: str) -> list[dict]:
    """The test licences with one more service plan in Business Premium."""
    skus = copy.deepcopy(SKUS)
    skus[0]["servicePlans"].append({"servicePlanName": plan, "provisioningStatus": "Success"})
    return skus


def _report(db, tenant_id):
    return data_reports.build(db, store.get_tenant(db, tenant_id), KEY, datetime.now(UTC))


def section(report, title):
    return next(s for s in report.sections if s.title == title)


def table(report, title) -> dict[str, dict]:
    s = section(report, title)
    return {str(row[0]): dict(zip(s.columns, row, strict=True)) for row in s.rows}


def tiles(report) -> dict:
    return {t.label: t.value for t in report.tiles}


def _run(db, tenant_id):
    return db.execute(
        "SELECT * FROM runs WHERE tenant_id = ? AND collector = 'software_weaknesses' ORDER BY id DESC LIMIT 1",
        (tenant_id,),
    ).fetchone()


def _parts(db, tenant_id) -> dict:
    return store.run_objects(db, _run(db, tenant_id)["id"], "weakness_status")[0]["parts"]


@pytest.fixture
def alpha(two_tenants):
    return two_tenants[0]


# -- The API client ----------------------------------------------------------------------------------


def _client(**kwargs):
    return defender_api.DefenderClient(lambda: "secret", sleep=lambda s: None, **kwargs)


@responses.activate
def test_pages_stay_on_its_own_host():
    """Microsoft's link to the next page can name another host; the token never goes there."""
    first, second = (
        {"value": [{"a": 1}], "@odata.nextLink": "https://evil.test/api/machines?$skiptoken=9"},
        {"value": [{"a": 2}, "odd"]},
    )
    responses.get(wkd.DEVICES_URL, json=first)
    responses.get(wkd.DEVICES_URL, json=second)
    result = _client().get_all("/machines", {"$top": "1"})
    assert result.items == [{"a": 1}, {"a": 2}] and not result.truncated
    assert [c.request.url for c in responses.calls] == [
        f"{wkd.DEVICES_URL}?%24top=1",
        f"{wkd.DEVICES_URL}?$skiptoken=9",
    ]
    assert {c.request.method for c in responses.calls} == {"GET"}


@responses.activate
def test_an_odd_next_link_is_an_error_not_the_end():
    responses.get(wkd.DEVICES_URL, json={"value": [], "@odata.nextLink": "https://evil.test/elsewhere"})
    with pytest.raises(defender_api.DefenderError):
        _client().get_all("/machines")


@responses.activate
def test_more_than_the_page_cap_is_said():
    responses.get(wkd.DEVICES_URL, json={"value": [{}], "@odata.nextLink": f"{wkd.DEVICES_URL}?$skiptoken=1"})
    assert _client().get_all("/machines", max_pages=2).truncated


@responses.activate
def test_waits_when_microsoft_says_to():
    waits = []
    responses.get(wkd.ADVICE_URL, status=429, headers={"Retry-After": "7"}, json={})
    responses.get(wkd.ADVICE_URL, json={"value": []})
    defender_api.DefenderClient(lambda: "t", sleep=waits.append).get_all("/recommendations")
    assert waits == [7.0]


@pytest.mark.parametrize(
    ("answer", "kind"),
    [
        (wkd.REFUSED, defender_api.DefenderAccessDenied),
        (wkd.error(401, "Unauthorized"), defender_api.DefenderAccessDenied),
        (wkd.UNLICENSED, defender_api.DefenderUnlicensed),
        (wkd.error(403, "Forbidden", "No active license found for this tenant"), defender_api.DefenderUnlicensed),
        (wkd.BROKEN, defender_api.DefenderError),
    ],
)
@responses.activate
def test_refusals_are_told_apart(answer, kind):
    responses.get(wkd.DEVICES_URL, status=answer[0], json=answer[1])
    with pytest.raises(defender_api.DefenderError) as caught:
        _client().get_all("/machines")
    assert type(caught.value) is kind


def test_tokens_are_asked_for_under_the_older_name():
    """Microsoft's documentation: some calls refuse a token for the host's own name."""
    asked = []

    class Graph:
        cloud = clouds.get("commercial")
        _session = limiter = None
        telemetry = ratelimit.Telemetry()
        _sleep = app = tenant = ""

        @staticmethod
        def resource_tokens(resource):
            asked.append(resource)
            return lambda: "t"

    client = defender_api.beside(Graph)
    assert asked == ["https://api.securitycenter.microsoft.com"]
    assert client.root == "https://api.security.microsoft.com"
    Graph.cloud = clouds.get("china")
    assert defender_api.beside(Graph) is None


# -- The collection ----------------------------------------------------------------------------------


def test_reads_every_page_and_keeps_no_paths(db, alpha):
    seed_tenant(db, alpha)
    run = _run(db, alpha)
    assert run["status"] == "succeeded", dict(run)
    asked = {r["endpoint"] for r in db.execute("SELECT endpoint FROM run_requests WHERE run_id = ?", (run["id"],))}
    assert asked == {e.key() for e in endpoints.DEFENDER}
    assert set(_parts(db, alpha).values()) == {"read"}
    kinds = ("weakness_status", "weakness_device", "weak_software", "software_ending", "weakness_attack")
    stored = json.dumps([store.run_objects(db, run["id"], k) for k in kinds])
    assert "chrome" in stored
    for private in ("C:\\\\", "ann.private", "HKEY", "203.0.113.7", "10.0.0.7"):
        assert private not in stored
    metrics = dict(db.execute("SELECT key, value FROM metrics WHERE run_id = ?", (run["id"],)).fetchall())
    assert metrics == {
        "software_weaknesses.open": 6,
        "software_weaknesses.attack": 2,
        "software_weaknesses.devices": 2,
    }


def test_not_approved_yet(db, alpha):
    seed_tenant(db, alpha, skus=with_plan("MDE_SMB"), weaknesses_kw={"status": dict.fromkeys(wkd.URLS, wkd.REFUSED)})
    assert _run(db, alpha)["status"] == "succeeded"  # a new permission is nothing gone wrong
    assert set(_parts(db, alpha).values()) == {"waiting"}
    report = _report(db, alpha)
    assert report.unavailable.startswith("Waiting for Alpha Ltd to approve read-only access to Defender for Endpoint")
    assert "What's new" not in report.unavailable  # it has an approval link of its own
    assert not report.tiles and not report.sections


@pytest.mark.parametrize("answer", [wkd.REFUSED, wkd.UNLICENSED])
def test_no_licence(db, alpha, answer):
    """Plan 1 doesn't include it, so a refusal isn't a permission to wait for."""
    seed_tenant(db, alpha, skus=with_plan("MDE_LITE"), weaknesses_kw={"status": dict.fromkeys(wkd.URLS, answer)})
    assert _run(db, alpha)["status"] == "succeeded"
    assert set(_parts(db, alpha).values()) == {"unlicensed"}
    report = _report(db, alpha)
    assert "licences don't include it" in report.unavailable and not report.tiles


def test_broken_answers_are_a_warning(db, alpha):
    seed_tenant(db, alpha, weaknesses_kw={"status": dict.fromkeys(wkd.URLS, wkd.BROKEN)})
    assert _run(db, alpha)["status"] == "partial"
    report = _report(db, alpha)
    assert "couldn't read" in report.unavailable and not report.tiles


@pytest.mark.parametrize(
    ("kw", "says"),
    [
        ({"devices": [], "software": [], "weaknesses": []}, "No device has reported"),
        ({"status": {wkd.DEVICES_URL: wkd.NOT_FOUND}, "software": [], "weaknesses": []}, "No device has reported"),
        ({"software": [], "weaknesses": []}, "listed devices but no software"),
    ],
)
def test_empty_answers_are_never_nought(db, alpha, kw, says):
    seed_tenant(db, alpha, skus=with_plan("MDE_SMB"), weaknesses_kw=kw)
    report = _report(db, alpha)
    assert says in report.unavailable and not report.tiles
    assert not db.execute("SELECT 1 FROM metrics WHERE key LIKE 'software_weaknesses.%'").fetchall()


def test_weaknesses_counted_but_not_listed(db, alpha):
    """The inventory counts weaknesses, and the list of them comes back empty: that isn't none."""
    seed_tenant(db, alpha, weaknesses_kw={"weaknesses": []})
    assert _run(db, alpha)["status"] == "partial"
    report = _report(db, alpha)
    assert tiles(report) == {"Known weaknesses": "Not known", "Unsupported software": 1}
    assert {r["State"] for r in table(report, DEVICES).values()} == {"Not known"}
    assert any("isn't known" in n for n in report.notes)
    assert "couldn't be read" in section(report, UPDATES).empty and "couldn't be read" in section(report, ATTACKS).empty


def test_a_real_nought(db, alpha):
    clean = [wkd.installed("m-ann", "microsoft", "windows_11")]
    seed_tenant(db, alpha, weaknesses_kw={"devices": wkd.DEVICES[:1], "software": clean, "weaknesses": []})
    report = _report(db, alpha)
    assert tiles(report) == {
        "Known weaknesses": 0,
        "Software with a known attack": 0,
        "Devices with weaknesses": 0,
        "Unsupported software": 0,
    }
    assert {t.tone for t in report.tiles} == {"ok"}
    assert table(report, SUMMARY)["Are there known weaknesses?"]["Answer"].startswith("None")
    assert table(report, DEVICES)["LAPTOP-ANN"]["State"] == "None found"


def test_software_not_read_but_weaknesses_are(db, alpha):
    seed_tenant(db, alpha, weaknesses_kw={"status": {wkd.SOFTWARE_URL: wkd.BROKEN}})
    report = _report(db, alpha)
    assert tiles(report)["Known weaknesses"] == 6 and tiles(report)["Unsupported software"] == "Not known"
    assert ENDED not in [s.title for s in report.sections]
    states = {name: r["State"] for name, r in table(report, DEVICES).items()}
    assert states["laptop-cat"] == "Not known"  # with no software listed, no weaknesses means nothing


def test_a_list_that_stops_part_way_isnt_counted(db, alpha, monkeypatch):
    calls = []
    real = defender_api.DefenderClient._get

    def broken(self, url, params):
        if "Vulnerabilities" in url:
            calls.append(url)
            if len(calls) == 2:
                raise defender_api.DefenderError(500, "x", "gone")
        return real(self, url, params)

    monkeypatch.setattr(defender_api.DefenderClient, "_get", broken)
    seed_tenant(db, alpha)
    report = _report(db, alpha)
    assert _parts(db, alpha)["weaknesses"] == "failed"
    assert tiles(report)["Known weaknesses"] == "Not known"
    assert all(r["Weaknesses"] == "Not known" for r in table(report, DEVICES).values())


# -- The report --------------------------------------------------------------------------------------


def test_report(db, alpha):
    seed_tenant(db, alpha)
    report = _report(db, alpha)
    assert report.unavailable is None
    assert [s.title for s in report.sections] == [SUMMARY, UPDATES, ENDED, ATTACKS, DEVICES]
    assert tiles(report) == {
        "Known weaknesses": 6,
        "Software with a known attack": 1,
        "Devices with weaknesses": 2,
        "Unsupported software": 1,
    }
    updates = table(report, UPDATES)
    assert list(updates) == ["Google Chrome", "Foxit PDF Reader"]
    chrome, foxit = updates["Google Chrome"], updates["Foxit PDF Reader"]
    assert chrome["What to do"] == "Update Google Chrome to version 143.0.1"
    assert (chrome["Weaknesses"], chrome["Share of all"], chrome["Critical"], chrome["High"], chrome["Devices"]) == (
        5,
        "83%",
        2,
        2,
        2,
    )
    assert (chrome["Known attack"], chrome["Different weaknesses"]) == ("In an attack kit", 3)
    assert foxit["What to do"].startswith("No update yet") and foxit["No update yet"] == 1

    answers = {q: r["Answer"] for q, r in table(report, SUMMARY).items()}
    assert answers["Are there known weaknesses?"] == "Yes: 6, on 2 of 4 devices."
    assert answers["Which updates would help most?"] == "Updating Google Chrome would close 5 of them (83%)."
    assert answers["Is there a known attack for any?"] == "Yes, for 2 of them, all the same one, in Google Chrome."
    assert answers["Is any software no longer supported?"] == (
        "Yes: old versions of Microsoft Office. Support ends soon for Contoso Scanner."
    )
    assert answers["Is every device covered?"] == "No: nothing is known about 1 of 4 devices."

    office = table(report, ENDED)["Microsoft Office"]
    assert office["Support"] == "No longer supported" and office["Versions"].parts == ("15.0", "16.0")
    attack = section(report, ATTACKS).rows[0]
    assert attack[0].safe_href == "https://www.cve.org/CVERecord?id=CVE-2026-1001" and attack[5] == 2

    seen = table(report, DEVICES)
    assert list(seen) == ["LAPTOP-ANN", "LAPTOP-BOB", "laptop-dan", "laptop-cat"]
    assert seen["LAPTOP-ANN"]["User"] == "ann@x.com" and seen["LAPTOP-ANN"]["State"] == "Fix first"
    assert seen["laptop-dan"]["Weaknesses"] == "Not known" and seen["laptop-cat"]["Weaknesses"] == 0
    assert any("1 more device on the network" in n for n in report.notes)
    assert any("1 device has not reported for over 30 days" in n for n in report.notes)


def test_every_table_adds_up_to_the_headline(db, alpha):
    seed_tenant(db, alpha)
    report = _report(db, alpha)
    total = tiles(report)["Known weaknesses"]
    assert sum(r["Weaknesses"] for r in table(report, UPDATES).values()) == total
    assert sum(r["Weaknesses"] for r in table(report, DEVICES).values() if r["Weaknesses"] != "Not known") == total


def test_an_exception_set_in_defender_isnt_recommended(db, alpha):
    advice = [wkd.advice("google", "chrome", "Google Chrome", "Update Google Chrome", status="Exception")]
    seed_tenant(db, alpha, weaknesses_kw={"advice": advice})
    report = _report(db, alpha)
    assert "exception is set" in table(report, UPDATES)["Google Chrome"]["What to do"]
    assert table(report, SUMMARY)["Which updates would help most?"]["Answer"] == "There are none to install yet."
    assert tiles(report)["Known weaknesses"] == 6  # still there


def test_without_advice_it_names_the_update(db, alpha):
    rows = [wkd.weakness("m-ann", "microsoft", "windows_11", "CVE-2026-1", update="December 2026 Security Updates")]
    seed_tenant(db, alpha, weaknesses_kw={"weaknesses": rows, "status": {wkd.ADVICE_URL: wkd.REFUSED}})
    report = _report(db, alpha)
    assert table(report, UPDATES)["Microsoft Windows 11"]["What to do"] == "Install December 2026 Security Updates"
    assert any("Defender's own advice" in n for n in report.notes)


def test_a_weakness_isnt_an_update_to_install(db, alpha):
    """Microsoft sometimes gives a weakness's own number where the update's name should be."""
    rows = [
        wkd.weakness("m-ann", "contoso", "viewer", "CVE-2026-1001", update="CVE-2026-1001"),
        wkd.weakness("m-ann", "contoso", "viewer", "CVE-2026-1002", update="CVE-2026-1001"),
        wkd.weakness("m-ann", "contoso", "viewer", "CVE-2026-1003", update="Viewer 5"),
        wkd.weakness("m-ann", "contoso", "reader", "CVE-2026-1004", update="CVE-2026-1004"),
    ]
    seed_tenant(db, alpha, weaknesses_kw={"weaknesses": rows, "advice": []})
    updates = table(_report(db, alpha), UPDATES)
    assert updates["Contoso Viewer"]["What to do"] == "Install Viewer 5"
    assert updates["Contoso Reader"]["What to do"] == "Update it"


def test_software_that_is_part_of_other_programs(db, alpha):
    """Microsoft has no instruction for these, only "Attention Required: vulnerabilities in Openssl"."""
    seed_tenant(
        db,
        alpha,
        weaknesses_kw={
            "software": [
                wkd.installed("m-ann", "openssl", "openssl", "3.0", weaknesses=1, ends=("EOS Version", -70)),
                wkd.installed("m-ann", "oracle", "jdk", "8.0", weaknesses=1, ends=("EOS Version", -70)),
                wkd.installed("m-ann", "oracle", "jdk", "17.0", ends=("EOS Version", -10)),
                wkd.installed("m-ann", "contoso", "viewer", weaknesses=1, ends=("EOS Software", -70)),
            ],
            "weaknesses": [
                *(wkd.weakness("m-ann", "openssl", "openssl", f"CVE-2026-300{n}") for n in range(3)),
                wkd.weakness("m-ann", "oracle", "jdk", "CVE-2026-4001"),
                wkd.weakness("m-ann", "contoso", "viewer", "CVE-2026-5001"),
                wkd.weakness("m-ann", "nodejs", "nodejs", "CVE-2026-6001", update="Node 24"),
            ],
            "advice": [
                wkd.advice("openssl", "openssl", "Openssl", "Attention Required: vulnerabilities in Openssl"),
                wkd.advice("oracle", "jdk", "Jdk", "Update Oracle Jdk"),
                wkd.advice("contoso", "viewer", "Viewer", "Update Contoso Viewer"),
                wkd.advice("nodejs", "nodejs", "Nodejs", "Nodejs has weaknesses"),
            ],
        },
    )
    report = _report(db, alpha)
    updates, ended, answers = (table(report, title) for title in (UPDATES, ENDED, SUMMARY))
    assert {name: row["What to do"] for name, row in updates.items()} == {
        "OpenSSL": "It's part of other programs: update or remove the ones that use it",
        "Contoso Viewer": "Replace it or remove it: no version is supported",
        "Node.js": "Install Node 24",
        "Oracle JDK": "Update Oracle JDK",
    }
    assert {name: row["What to do"] for name, row in ended.items()} == {
        name: updates[name]["What to do"] for name in ("OpenSSL", "Contoso Viewer", "Oracle JDK")
    }
    assert ended["Oracle JDK"]["Versions"].parts == ("8.0", "17.0")
    helps = answers["Which updates would help most?"]["Answer"]
    assert "OpenSSL" not in helps and "Oracle JDK" in helps
    unsupported = answers["Is any software no longer supported?"]
    assert unsupported["Answer"] == "Yes: Contoso Viewer, and old versions of OpenSSL and Oracle JDK."
    assert unsupported["What to do"] == "Replace or update each one."


@pytest.mark.parametrize(
    ("codes", "name"),
    [
        (("google", "chrome", "Chrome"), "Google Chrome"),
        (("nodejs", "nodejs", "Nodejs"), "Node.js"),
        (("microsoft", ".net_framework"), "Microsoft .NET Framework"),
        (("videolan", "vlc_media_player"), "VideoLAN VLC Media Player"),
        (("7-zip", "7-zip"), "7-Zip"),
        (("notepad++", "notepad++"), "Notepad++"),
        (("notepad_plus_plus", "notepad++"), "Notepad++"),
        (("git-scm", "git"), "Git"),
        (("goto", "go"), "Goto Go"),
        (("contoso", "visionsql"), "Contoso Visionsql"),
        (("", "", "Openssl"), "OpenSSL"),
        (("", ""), "Not named"),
    ],
)
def test_software_has_the_name_people_know(codes, name):
    assert weaknesses.software_name(*codes) == name


def test_nothing_new_isnt_a_change(db, alpha):
    """More weaknesses in software already listed isn't a change; an attack being published is."""
    seed_tenant(db, alpha)
    before = _report(db, alpha)
    more = [*wkd.WEAKNESSES, wkd.weakness("m-ann", "google", "chrome", "CVE-2026-1009")]
    seed_tenant(db, alpha, weaknesses_kw={"weaknesses": more})
    after = _report(db, alpha)
    for title in (UPDATES, DEVICES, ATTACKS, ENDED):
        found = month_changes.compare_sections(section(before, title), section(after, title))
        assert not found or not found.changes, title
    more.append(
        wkd.weakness("m-bob", "foxit", "pdf_reader", "CVE-2026-2002", attack="ExploitIsPublic", severity="Medium")
    )
    seed_tenant(db, alpha, weaknesses_kw={"weaknesses": more})
    changed = month_changes.compare_sections(section(before, UPDATES), section(_report(db, alpha), UPDATES))
    assert [c.subject for c in changed.changes] == ["Foxit PDF Reader"]


def test_pages_downloads_and_every_client(client, db, two_tenants):
    alpha, bravo = two_tenants
    seed_tenant(db, alpha)
    make_user(db, "admin")
    login(client, "admin")
    for ext in ("", ".csv", ".xlsx", ".pdf"):
        assert client.get(f"/tenants/{alpha}/data/{KEY}{ext}").status_code == 200, ext
    tenants = [store.get_tenant(db, t) for t in two_tenants]
    rollup = rollups.data_rollup(db, tenants, KEY, datetime.now(UTC))
    assert len(rollup.rows) == 2
    assert client.get(f"/across/{KEY}").status_code == 200
    report = _report(db, bravo)
    assert "hasn't been collected" in report.unavailable or "haven't been collected" in report.unavailable


def test_only_the_software_that_makes_it_urgent_is_named():
    updates = Section(software_weaknesses.UPDATES, ["Software", "Known attack", "Critical"])
    for row in (["Chrome", "In an attack kit", 2], ["Acrobat", "None known", 1], ["Zoom", "None known", 0]):
        updates.add(row)
    report = SimpleNamespace(sections=[updates])
    cells = {"Software to update": Many(["Chrome", "Acrobat", "Zoom"]), "With a known attack": 1}
    assert software_weaknesses.update_first(report, cells) == "Chrome"
    assert software_weaknesses.update_first(report, cells | {"With a known attack": 0}) == "Chrome, Acrobat"
    assert software_weaknesses.update_first(SimpleNamespace(sections=[]), cells) == "Chrome, Acrobat, Zoom"
