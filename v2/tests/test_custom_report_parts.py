"""Hiding parts of a custom report's blocks, figures from any report, versions, folders and Removed."""

from __future__ import annotations

import html
import json
import re
from datetime import UTC, datetime, timedelta

import pytest

from officesentry import issued, report_access, store
from officesentry.reports import data_reports, design_versions, designs, timeline, views
from tests.conftest import login, make_user
from tests.seed import seed_tenant
from tests.test_report_designs import _block, _doc, _staff, _text

LICENCES = "licences"


def _refs(db, tenant: int, *keys: str) -> list[str]:
    ctx = designs.Context(db, store.get_tenant(db, tenant))
    return [f"{k}|{label}" for k in keys for label, _ in designs.figures_of(ctx, k)[:2]]


def _render(db, tenant: int, *blocks: dict) -> list[designs.Rendered]:
    doc = designs.clean(_doc(*blocks))
    return [r for row in designs.render(designs.Context(db, store.get_tenant(db, tenant)), doc) for r in row]


def _hidden(block: dict, *keys: str) -> dict:
    return {**block, "hide": list(keys)}


# -- Hiding -----------------------------------------------------------------------------------------------------------


def _marks(page: str) -> list[str]:
    return [html.unescape(m) for m in re.findall(r'data-part="([^"]*)"', page)]


@pytest.mark.parametrize("kind", list(designs.WIDGETS))
def test_each_part_of_a_block_can_go_and_takes_nothing_else_with_it(client, db, two_tenants, kind):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    _staff(client, db)
    block = _block(kind)
    if kind == "data_table":
        block["settings"] = {"report": LICENCES, "max_tables": 2}
    if kind == "report_figures":
        block["settings"] = {"figures": _refs(db, alpha, LICENCES, "admins")}
    if kind == "text":
        block["settings"] = {"text": "Hello"}
    did = designs.create(db, "Parts", "test", _doc(block))
    url = f"/reporting/designs/{did}/preview?tenant={alpha}"
    before = _marks(_text(client.get(url)))
    [item] = _render(db, alpha, block)
    assert len({p.key for p in item.parts}) == len(item.parts), "two parts share a key"
    offered = {p.key for p in item.parts}
    assert set(before) <= offered, "the preview marks something the settings don't offer"
    for part in (p for p in item.parts if not p.setting):
        designs.save(db, did, _doc(_hidden(block, part.key)))
        page = _text(client.get(url))
        after = _marks(page)
        assert "be built for this client" not in page
        assert part.key not in after, part
        # A table takes its own columns and count with it. Nothing else may go.
        gone = set(before) - set(after) - {part.key}
        assert all(part.key.startswith("table:") and g.split(":", 1)[1].startswith(part.name) for g in gone), (
            part,
            gone,
        )
        [now] = _render(db, alpha, _hidden(block, part.key))
        assert part.key in {p.key for p in now.parts} or part.key.startswith("table:"), "it can't be put back"


def test_a_hidden_change_leaves_the_figure_it_was_under(client, db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    _staff(client, db)
    did = designs.create(db, "K", "t", _doc(_block("kpis", keys=["mfa.registered_pct", "stale"])))
    url = f"/tenants/{alpha}/designs/{did}"
    values = re.findall(r'<div class="value[^"]*"><span>([^<]+)', _text(client.get(url)))
    keys = [f"{k}:mfa.registered_pct" for k in ("change", "bar", "note")]
    designs.save(db, did, _doc(_hidden(_block("kpis", keys=["mfa.registered_pct", "stale"]), *keys)))
    page = _text(client.get(url))
    assert re.findall(r'<div class="value[^"]*"><span>([^<]+)', page) == values and len(values) == 2
    assert 'class="meter"' not in page and "data-part" not in page  # the marks are for the editor alone


def test_a_hidden_column_is_nowhere_in_what_the_client_gets(client, db, two_tenants, monkeypatch):
    """The price of a licence, say: not on the page, in the PDF's page or in the month-end preview."""
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    _staff(client, db)
    report = designs.Context(db, store.get_tenant(db, alpha)).report("admins")
    section = next(s for s in report.sections if len(s.rows) and len(s.columns) > 2)
    column = section.columns[1]
    cells = {str(r[1]) for r in section.rows if r[1]} - {
        str(c) for r in section.rows for i, c in enumerate(r) if i != 1
    }
    assert cells
    block = _block("data_table", report="admins", tables=[section.title], figures=False)
    [item] = _render(db, alpha, block)
    assert column in item.data["sections"][0]["columns"]
    [item] = _render(db, alpha, _hidden(block, designs.part_key("col", section.title, column)))
    drawn = item.data["sections"][0]
    assert column not in drawn["columns"] and all(len(r) == len(drawn["columns"]) for r in drawn["rows"])
    assert not cells & {str(c) for r in drawn["rows"] for c in r}


def test_unticking_every_key_figure_shows_none(db, two_tenants):
    """It used to bring all six back."""
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    [item] = _render(db, alpha, _block("kpis", keys=[]))
    assert item.data is None and item.empty == "No key figures chosen." and len(item.parts) >= 6


def test_hide_is_cleaned_like_everything_else():
    doc = designs.clean(
        {"blocks": [{"kind": "text", "hide": ["a", 1, None, "a", "x" * 900, ""]}, {"kind": "text", "hide": "a"}]}
    )
    assert doc["blocks"][0]["hide"] == ["a", "x" * designs.KEY_MAX] and "hide" not in doc["blocks"][1]


# -- Tables -----------------------------------------------------------------------------------------------------------


def test_a_table_block_picks_its_tables_rows_and_order(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    ctx = designs.Context(db, store.get_tenant(db, alpha))
    key = next(
        k for k in data_reports.REPORTS
        if len((r := ctx.report(k)).sections) > 1 and any(any(s.flags) and not all(s.flags) for s in r.sections)
    )  # fmt: skip
    report = ctx.report(key)
    section = next(s for s in report.sections if any(s.flags) and not all(s.flags))
    whole = _block("data_table", report=key, tables=[section.title], max_rows=100)
    [item] = _render(db, alpha, whole)
    assert [x["section"].title for x in item.data["sections"]] == [section.title]
    assert item.data["sections"][0]["total"] == len(section.rows) and item.data["sections"][0]["of"] == 0

    flagged = {**whole, "settings": {**whole["settings"], "only": "flagged"}}
    [item] = _render(db, alpha, flagged)
    drawn = item.data["sections"][0]
    assert drawn["total"] == sum(1 for f in section.flags if f) and all(drawn["flags"])
    assert drawn["of"] == len(section.rows)  # "3 of 12", so it isn't taken for the report's own count

    column = section.columns[0]
    for order in ("asc", "desc"):
        [item] = _render(db, alpha, {**whole, "settings": {**whole["settings"], "sort": column, "order": order}})
        names = [str(r[0]).casefold() for r in item.data["sections"][0]["rows"]]
        assert names == sorted(names, reverse=order == "desc")
    # An older design says how many tables, not which: it draws what it always has.
    [item] = _render(db, alpha, _block("data_table", report=key, max_tables=2))
    assert [x["section"].title for x in item.data["sections"]] == [s.title for s in report.sections[:2]]


def test_a_chart_goes_with_a_column_it_is_drawn_from():
    section = data_reports.Section(
        "Apps", ["Name", "Kind", "Cost"], [["a", "x", 5], ["b", "y", 7]], flags=["high", None],
        chart=data_reports.Chart("Kind", ("Cost",)),
    )  # fmt: skip
    drawn = lambda *hide: bool(designs._shown(section, 10, hide, chart_as="apps")["figure"])  # noqa: E731
    key = designs.part_key
    assert drawn() and drawn(key("flag", "Apps")) and not drawn(key("col", "Apps", "Cost"))
    assert not drawn(key("col", "Apps", "Kind"))
    section.chart = data_reports.Chart(views.FLAG)
    assert drawn(key("col", "Apps", "Kind")) and not drawn(key("flag", "Apps"))


# -- Figures from any report ------------------------------------------------------------------------------------------


def test_a_picked_figure_is_the_number_its_report_shows(client, db, two_tenants):
    alpha, bravo = two_tenants
    seed_tenant(db, alpha)
    _staff(client, db)
    did = designs.create(db, "F", "t", {})
    answer = client.get(f"/reporting/designs/{did}/figures?tenant={alpha}&report={LICENCES}").get_json()["figures"]
    report = data_reports.build(db, store.get_tenant(db, alpha), LICENCES, datetime.now(UTC))
    assert answer == [{"label": t.label, "value": str(t.value)} for t in [*report.tiles, *report.highlights]] and answer
    [item] = _render(
        db, alpha, _block("report_figures", figures=[f"{LICENCES}|{answer[0]['label']}", f"{LICENCES}|Gone"])
    )
    assert [str(f["tile"].value) for f in item.data["figures"]] == [answer[0]["value"]]
    assert "Gone" in item.data["missing"][0]
    assert client.get(f"/reporting/designs/{did}/figures?tenant={alpha}&report=nope").status_code == 404


def test_figures_ask_for_the_access_their_report_does(client, db, two_tenants):
    """Picking, seeing and sending a figure all need what opening its report on that client does."""
    alpha, bravo = two_tenants
    seed_tenant(db, alpha)
    did = designs.create(db, "F", "t", _doc(_block("report_figures", figures=_refs(db, alpha, LICENCES))))
    assert designs.detail_reports(designs.get(db, did)) == {LICENCES}
    needs = report_access.sent_report_capabilities(db, designs.key_of(did))
    assert needs >= report_access.whole_report_capabilities(LICENCES)
    area = next(iter(report_access.whole_report_capabilities(LICENCES)))
    uid = make_user(db, "narrow", role="analyst", tenants=[alpha])
    db.execute(
        "INSERT INTO user_access (user_id, capability, allow, created_at) VALUES (?, ?, 0, '2026-01-01T00:00:00Z')",
        (uid, area),
    )
    login(client, "narrow")
    assert client.get(f"/reporting/designs/{did}/figures?tenant={alpha}&report={LICENCES}").status_code == 403
    page = _text(client.get(f"/tenants/{alpha}/designs/{did}"))
    assert 'class="kpi' not in page
    # Another client's id falls back to one they see, as the preview does, never to that client.
    assert client.get(f"/reporting/designs/{did}/figures?tenant={bravo}&report=admins").status_code == 200


# -- Words ------------------------------------------------------------------------------------------------------------


def test_text_has_lists_and_bold_and_never_markup(client, db, two_tenants):
    alpha, _ = two_tenants
    _staff(client, db)
    text = "Hi **{client}**,\nsecond line\n- one\n- <b>two</b>\n\n- three\n\nBye ** alone"
    did = designs.create(db, "T", "t", _doc(_block("text", text=text)))
    page = _text(client.get(f"/tenants/{alpha}/designs/{did}"))
    assert (
        "<p>Hi <strong>Alpha Ltd</strong>, second line</p><ul><li>one</li><li>&lt;b&gt;two&lt;/b&gt;</li></ul>" in page
    )
    assert "<ul><li>three</li></ul><p>Bye ** alone</p>" in page


def test_landscape_turns_the_sheet(client, db, two_tenants):
    alpha, _ = two_tenants
    _staff(client, db)
    did = designs.create(db, "L", "t", _doc(_block("text", text="x"), page="landscape", cover="full"))
    assert '<article class="doc-compact wide">' in _text(client.get(f"/tenants/{alpha}/designs/{did}"))


# -- Saving -----------------------------------------------------------------------------------------------------------


def _save(client, did: int, *blocks: dict, **more):
    body = {**_doc(*blocks), **more}
    return client.post(f"/reporting/designs/{did}", data=json.dumps(body), content_type="application/json")


def _later(db, did: int, minutes: int) -> None:
    """As if every version so far was made that much earlier."""
    for v in db.execute("SELECT * FROM report_design_versions WHERE design_id = ?", (did,)).fetchall():
        moved = [
            (datetime.fromisoformat(v[k]) - timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")
            for k in ("started_at", "saved_at")
        ]
        db.execute("UPDATE report_design_versions SET started_at = ?, saved_at = ? WHERE id = ?", (*moved, v["id"]))


def _said(db, did: int) -> list[str]:
    return [designs.document(v)["blocks"][0]["settings"]["text"] for v in design_versions.of(db, designs.get(db, did))]


def test_versions_are_stretches_of_editing_and_can_be_gone_back_to(client, db, two_tenants):
    _staff(client, db, "admin")
    did = designs.create(db, "V", "admin", _doc(_block("text", text="one")))
    db.execute("UPDATE report_designs SET created_at = '2026-01-01T00:00:00Z' WHERE id = ?", (did,))
    _save(client, did, _block("text", text="two"))
    _save(client, did, _block("text", text="three"))
    assert _said(db, did) == ["three", "one"]  # the same half hour is one version, and how it began is kept
    _later(db, did, 31)
    _save(client, did, _block("text", text="four"))
    assert _said(db, did) == ["four", "three", "one"]
    three = design_versions.of(db, designs.get(db, did))[1]["id"]
    page = _text(client.get(f"/reporting/designs/{did}/versions?version={three}"))
    assert "Go back to this version" in page and "Changed Text" in page
    assert client.post(f"/reporting/designs/{did}/versions/{three}/restore").status_code == 302
    assert _said(db, did) == ["three", "four", "three", "one"]  # so going back can be taken back
    assert designs.document(designs.get(db, did))["blocks"][0]["settings"]["text"] == "three"
    other = designs.create(db, "Other", "admin", _doc(_block("text", text="x")))
    assert client.post(f"/reporting/designs/{other}/versions/{three}/restore").status_code == 404
    assert client.get(f"/reporting/designs/{other}/preview?version={three}").status_code == 404


def test_a_named_version_outlasts_the_rest(client, db, two_tenants):
    _staff(client, db, "admin")
    did = designs.create(db, "V", "admin", _doc(_block("text", text="0")))
    client.post(f"/reporting/designs/{did}/versions/name", data={"label": " Sent  in June "})
    for n in range(1, design_versions.KEPT + 5):
        designs.save(db, did, _doc(_block("text", text=str(n))), user="admin", apart=True)
    found = design_versions.of(db, designs.get(db, did))
    assert len(found) == design_versions.KEPT + 1
    assert found[-1]["label"] == "Sent in June" and _said(db, did)[-1] == "0"


def test_saving_the_same_again_changes_nothing(client, db, two_tenants):
    _staff(client, db)
    did = designs.create(db, "V", "analyst", _doc(_block("text", text="one")))
    row = designs.get(db, did)
    assert _save(client, did, *designs.document(row)["blocks"]).get_json()["revision"] == 1
    assert designs.get(db, did)["updated_at"] is None and not design_versions.of(db, row)


def test_two_people_editing_dont_undo_each_other_unseen(client, db, two_tenants):
    _staff(client, db)
    did = designs.create(db, "V", "analyst", _doc(_block("text", text="one")))
    designs.save(db, did, _doc(_block("text", text="theirs")), user="sam")
    resp = _save(client, did, _block("text", text="mine"), revision=1)
    assert (
        resp.status_code == 409
        and resp.get_json()["conflict"]
        and "sam changed this report" in resp.get_json()["error"]
    )
    assert _said(db, did)[0] == "theirs"
    resp = _save(client, did, _block("text", text="mine"), revision=1, over=True)
    assert resp.get_json()["revision"] == 3 and _said(db, did) == ["mine", "theirs", "one"]  # theirs is a version still
    assert _save(client, did, _block("text", text="more"), revision=3).status_code == 200


# -- Folders and Removed ----------------------------------------------------------------------------------------------


def test_folders_narrow_the_list(client, db, two_tenants):
    _staff(client, db, "admin")
    a = designs.create(db, "Alpha pack", "admin", folder="Board packs")
    designs.create(db, "Beta pack", "admin")
    client.post(
        f"/reporting/designs/{designs.create(db, 'Gamma', 'admin')}/rename",
        data={"name": "Gamma", "folder": " board  PACKS "},
    )
    page = _text(client.get("/reporting/designs?folder=Board+packs"))
    assert "Alpha pack" in page and "Gamma" in page and "Beta pack" not in page
    assert designs.folders(designs.list_designs(db)) == {"Board packs": 2}
    client.post(f"/reporting/designs/{a}/rename", data={"name": "Alpha pack", "folder": ""})
    assert designs.get(db, a)["folder"] == ""
    assert "Beta pack" in _text(client.get("/reporting/designs?folder=nope"))


def test_a_removed_report_waits_and_comes_back_whole(client, db, two_tenants):
    alpha, _ = two_tenants
    _staff(client, db, "admin")
    did = designs.create(db, "Pack", "admin", _doc(_block("text", text="one")))
    designs.save(db, did, _doc(_block("text", text="two")), user="sam")
    client.post(f"/reporting/designs/{did}/delete")
    for url in (f"/tenants/{alpha}/designs/{did}", f"/reporting/designs/{did}", f"/reporting/designs/{did}/versions"):
        assert client.get(url).status_code == 404, url
    assert not designs.list_designs(db) and _save(client, did, _block("text", text="x")).status_code == 404
    assert "Put back" in _text(client.get("/reporting/designs?removed=1"))
    client.post(f"/reporting/designs/{did}/put-back")
    assert designs.get(db, did)["name"] == "Pack" and _said(db, did) == ["two", "one"]
    assert client.post(f"/reporting/designs/{did}/delete-for-good").status_code == 404  # only from Removed

    designs.remove(db, did, "admin")
    now = datetime.now(UTC)
    assert designs.prune(db, now + designs.REMOVED_FOR - timedelta(hours=1)) == 0
    assert designs.prune(db, now + designs.REMOVED_FOR + timedelta(hours=1)) == 1
    assert not designs.removed(db) and not db.execute("SELECT COUNT(*) FROM report_design_versions").fetchone()[0]


def test_only_who_may_remove_one_puts_it_back_or_deletes_it(client, db, two_tenants):
    did = designs.create(db, "Pack", "admin")
    designs.remove(db, did, "admin")
    _staff(client, db, "analyst")
    for action in ("put-back", "delete-for-good"):
        assert client.post(f"/reporting/designs/{did}/{action}").status_code == 403
    assert "Put back" not in _text(client.get("/reporting/designs?removed=1"))


def test_a_sent_file_still_asks_for_what_the_report_showed_then(client, db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    did = designs.create(db, "Pack", "admin", _doc(_block("data_table", report=LICENCES)))
    kind = designs.key_of(did)
    issued.archive(
        db, alpha, [issued.IssuedFile(kind, "Pack", "pack.pdf", "application/pdf", b"%PDF")],
        period="2026-10", trigger="schedule", user=None, to=["a@b.test"],
    )  # fmt: skip
    fid = db.execute("SELECT id FROM issued_reports").fetchone()[0]
    area = next(iter(report_access.whole_report_capabilities(LICENCES)))
    make_user(db, "wide", role="analyst", tenants=[alpha])
    uid = make_user(db, "narrow", role="analyst", tenants=[alpha])
    db.execute(
        "INSERT INTO user_access (user_id, capability, allow, created_at) VALUES (?, ?, 0, '2026-01-01T00:00:00Z')",
        (uid, area),
    )
    url = f"/tenants/{alpha}/report-history"

    def check(when: str) -> None:
        for name, status in (("narrow", 403), ("wide", 200)):
            login(client, name)
            assert client.get(f"{url}/{fid}").status_code == status, (when, name)
            assert (f"{url}/{fid}" in _text(client.get(url))) is (status == 200), (when, name)
            client.post("/logout")
        without = [k for k in data_reports.REPORTS if area not in report_access.report_capabilities(k)]
        assert timeline._file_opens(db, kind, lambda key: True), when
        assert not timeline._file_opens(db, kind, lambda key: key in (*without, timeline.FINDINGS)), when

    check("as it was sent")
    designs.save(db, did, _doc(_block("text", text="only words now")), user="admin")
    assert report_access.sent_report_capabilities(db, kind) == {"reports.security"}  # what sending it takes now
    check("changed since")
    designs.remove(db, did, "admin")
    check("removed")
    designs.delete(db, did)
    check("deleted")
    assert designs.create(db, "Another", "admin") != did  # or its files would be taken for this one's
    db.execute("DELETE FROM report_designs_gone")  # deleted by an earlier release: only for who opens every area
    login(client, "wide")
    assert client.get(f"{url}/{fid}").status_code == 403
    client.post("/logout")
    make_user(db, "boss")
    login(client, "boss")
    assert client.get(f"{url}/{fid}").status_code == 200
