"""Made-up registry answers, and rows as the domain names collector stores them."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from officesentry import client_settings, domain_lookups, domain_names, store

ISO = "%Y-%m-%dT%H:%M:%SZ"


def at(days: float = 0) -> datetime:
    return datetime.now(UTC) + timedelta(days=days)


def answer(name: str, ends=300, registrar="Example Registrar Ltd", servers=("ns1", "ns2"), status=("active",), **extra):
    """A registry's answer about ``name``, which runs out ``ends`` days from now (None: it gives no date)."""
    events = [{"eventAction": "registration", "eventDate": "2009-05-01T10:00:00Z"}]
    if ends is not None:
        events.append({"eventAction": "expiration", "eventDate": at(ends).strftime(ISO)})
    person = [["version", {}, "text", "4.0"], ["fn", {}, "text", "Priya Private"], ["tel", {}, "uri", "tel:+44.1"]]
    return {
        "objectClassName": "domain",
        "ldhName": name.upper(),
        "status": list(status),
        "events": events,
        "nameservers": [{"objectClassName": "nameserver", "ldhName": f"{s}.dns.example"} for s in servers],
        "entities": [
            {"roles": ["registrar"], "vcardArray": ["vcard", [["fn", {}, "text", registrar]]]},
            {"roles": ["registrant"], "vcardArray": ["vcard", person]},
        ],
        "links": [{"rel": "related", "href": f"https://rdap.registrar.example/domain/{name}"}],
        **extra,
    }


def row(name: str, *, days_ago: float = 1, **kwargs) -> dict:
    """What's stored after a registry answered about ``name`` ``days_ago`` days ago."""
    empty = domain_names.unasked(domain_names.lookup(name), [name])
    facts = domain_names.read(answer(name, **kwargs), name)
    return domain_names.answered(empty, at(-days_ago), facts)


def gone(name: str) -> dict:
    """What's stored about a name the registry and DNS both had nothing on, two days running."""
    row_ = domain_names.not_found(row(name, days_ago=9), at(-1), in_dns=False)
    return domain_names.not_found(row_, at(), in_dns=False)


def switch_on(db) -> None:
    domain_lookups.switch(db, True, "admin")


def leave_out(db, tenant_id: int) -> None:
    client_settings.save(db, tenant_id, client_settings.LOOKUP_KEY, domain_lookups.OUT, "admin")


def store_rows(db, tenant_id: int, rows: dict[str, dict]) -> None:
    """A finished collection holding ``rows``."""
    db.execute("DELETE FROM runs WHERE tenant_id = ? AND status = 'queued'", (tenant_id,))
    run_id = store.enqueue_run(db, tenant_id, domain_names.COLLECTOR)
    store.add_objects(db, run_id, domain_names.KIND, list(rows.items()))
    store.finish_run(db, run_id, "succeeded", None)
