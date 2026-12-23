from datetime import UTC, datetime, timedelta

from officesentry import store
from officesentry.collectors.service_health import message
from officesentry.reports import data_reports, rollups


def collect(db, tenant, objects, status="succeeded"):
    run = store.enqueue_run(db, tenant, SOURCE)
    for kind, items in objects.items():
        store.add_objects(db, run, kind, items)
    store.finish_run(db, run, status)
    return run


def build(db, tenant, **kwargs):
    result = data_reports.build(db, store.get_tenant(db, tenant), KEY, **kwargs)
    assert "couldn't be built" not in (result.unavailable or "")
    return result


SOURCE, KEY = "service_health", "message-revisions"


def posts(db, tenant, values, status="read"):
    return collect(
        db,
        tenant,
        {
            "service_health_status": [("status", {"parts": {"messages": status}})],
            "service_message": [("MC1", values)] if values else [],
        },
    )


def test_same_post_across_clients_and_return(db, two_tenants):
    alpha, beta = two_tenants
    original = message(
        {"title": "Release", "body": {"content": "Never store this"}, "actionRequiredByDateTime": "2027-01-01"}
    )
    assert "body" not in original
    posts(db, alpha, original)
    posts(db, beta, {"title": "Other client"})
    posts(db, alpha, None)
    posts(db, alpha, {**original, "actBy": "2027-02-01"})
    posts(db, beta, {"title": "Revised title"})
    changed, listing, _ = build(db, alpha).sections
    assert [r[3] for r in listing.rows] == ["Returned", "No longer listed"]
    assert len(changed.rows) == 1
    assert "2027-01-01" in str(changed.rows[0][3]) and "2027-02-01" in str(changed.rows[0][4])
    tenants = [store.get_tenant(db, t) for t in two_tenants]
    combined = rollups.all_rows(db, tenants, KEY).report.sections[0]
    assert [(r[0], r[3]) for r in combined.rows] == [
        (tenants[0]["name"], "Release"),
        (tenants[1]["name"], "Revised title"),
    ]
    assert "Never store this" not in str(combined.rows)
    assert len(rollups.all_rows(db, tenants[:1], KEY).report.sections[0].rows) == 1


def test_missing_feed_is_not_a_disappearance(db, two_tenants):
    tenant, _ = two_tenants
    for services in (["A", "B"], ["B", "A"]):
        posts(db, tenant, {"services": services, "updated": "2026-10-01"})
    posts(db, tenant, None, "failed")
    posts(db, tenant, {"services": ["A", "B"], "updated": "2026-10-02"})
    revised, listing, gaps = build(db, tenant).sections
    assert len(revised.rows) == 1 and "Updated" in str(revised.rows[0][3])
    assert not listing.rows and len(gaps.rows) == 1


def test_replay_uses_collected_posts_without_crossing_an_as_of_cutoff(db, two_tenants):
    tenant, _ = two_tenants
    earlier = datetime.now(UTC) - timedelta(days=1)
    posts(db, tenant, {"title": "Original"})
    posts(db, tenant, {"title": "Updated"})
    assert len(build(db, tenant, now=earlier).sections[0].rows) == 1
    assert build(db, tenant, as_of=earlier).unavailable


def test_a_run_of_collections_with_the_same_reason_is_one_row(db, two_tenants):
    tenant, _ = two_tenants
    start = datetime.now(UTC) - timedelta(days=10)
    states = ("waiting", "waiting", "waiting", "failed", "read", "failed", "read")
    for day, state in enumerate(states):
        run = posts(db, tenant, {"title": "Release", "updated": f"2026-10-0{day + 1}T09:30:15.1234567Z"}, state)
        at = (start + timedelta(days=day)).strftime("%Y-%m-%dT%H:%M:%SZ")
        db.execute("UPDATE runs SET finished_at = ? WHERE id = ?", (at, run))

    def on(day):
        return (start + timedelta(days=day)).strftime("%Y-%m-%d %H:%M")

    report = build(db, tenant)
    assert report.sections[2].rows == [
        [on(5), on(5), 1, "Message centre not fully read"],
        [on(3), on(3), 1, "Message centre not fully read"],
        [on(0), on(2), 3, "The client hadn't approved the permission yet"],
    ]
    figures = {h.label: h.value for h in report.highlights}
    assert figures["Collections not compared"] == 5  # collections, not rows
    # Dates are to the minute, without Microsoft's fractions of a second.
    posts(db, tenant, {"title": "Release", "updated": "2026-10-09T11:45:00.5Z"})
    revised = build(db, tenant).sections[0].rows
    assert "2026-10-07 09:30" in str(revised[0][3]) and str(revised[0][4]).endswith("2026-10-09 11:45")
