"""The demo's clients, and what the checks on the Summary and Detailed PDFs share (``test_papers``)."""

import importlib.util
import re
from contextlib import closing
from pathlib import Path

import pytest

from officesentry import store
from officesentry.config import load_config
from officesentry.crypto import Vault
from officesentry.db import connect, migrate
from officesentry.reports import data_reports
from officesentry.reports.cells import display
from officesentry.reports.paper_links import Links
from officesentry.reports.papers.model import Read
from officesentry.snapshot import TenantSnapshot

NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")
SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "demo_data.py"


@pytest.fixture(scope="module")
def demo(tmp_path_factory):
    """The demo's clients in a database of their own, and every report on them, each built once."""
    spec = importlib.util.spec_from_file_location("demo_data", SCRIPT)
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    cfg = load_config(data_dir=tmp_path_factory.mktemp("papers"), testing=True, secure_cookies=False)
    with closing(connect(cfg.db_path)) as db:
        migrate(db)
        yield Demo(db, script.populate(db, Vault(cfg.encryption_keys)))


class Demo:
    def __init__(self, db, ids: list[int]):
        self.db, self.ids, self._made = db, ids, {}
        self.tenants = [store.get_tenant(db, i) for i in ids]

    def report(self, tenant, key: str):
        made = (tenant["id"], key)
        if made not in self._made:
            self._made[made] = data_reports.build_joined(self.db, tenant, key, opens=lambda *a, **k: True)
        return self._made[made]

    def reports(self, key: str) -> list:
        """One report on every client whose data it has."""
        found = [self.report(t, key) for t in self.tenants]
        return [r for r in found if not r.unavailable]

    def links(self, tenant) -> Links:
        return Links(TenantSnapshot(self.db, tenant))


def numbers(words: str) -> set[str]:
    return {n.replace(",", "") for n in NUMBER.findall(words)}


def known(report) -> set[str]:
    """Every number the report itself shows, and how many rows each of its tables has, in all and by how serious."""
    said = [report.title, report.summary, report.footnote or "", report.notice or "", *report.notes]
    for f in (*report.tiles, *report.highlights):
        said += [f.label, str(f.value), f.foot or ""]
    out = set()
    for s in report.sections:
        rows = s.uncut or s
        said += [s.title, s.intro, *s.columns, *(display(c) for row in rows.rows for c in row)]
        out |= {str(len(rows.rows)), str(rows.flagged), *(str(rows.flags.count(f)) for f in set(rows.flags))}
    return out | numbers(" ".join(said))


def summary_words(owner) -> str:
    """Everything a Summary says, without its table: those cells are the report's own."""
    out = [owner.story.headline, owner.story.deck, owner.story.inside, owner.lead, *owner.text, owner.pull]
    out += [owner.asking_for, *(x for f in (*owner.figures, *owner.feet) for x in f)]
    out += [x for label, value, *_ in owner.blocks for x in (label, value)]
    out += [x for a in owner.asks for x in (a.title, a.why, a.you)]
    return " ".join(str(x) for x in out if x)


def summary_of(report):
    """What the report's paper writes about this client: None when the paper leaves it to the plain version."""
    from officesentry.reports.papers import PAPERS

    paper = PAPERS[report.key]
    return paper.owner(Read(report)) if paper.owner else None
