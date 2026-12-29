"""The papers, by report (``model.Paper``). Each area has a module of its own with its ``PAPERS``."""

from __future__ import annotations

from . import access, devices, documents, licences, mail, people, sharing, storage
from .model import Paper

PAPERS: dict[str, Paper] = {}
for _area in (access, devices, documents, licences, mail, people, sharing, storage):
    if twice := PAPERS.keys() & _area.PAPERS.keys():
        raise ValueError(f"Two papers for {', '.join(sorted(twice))}")
    PAPERS.update(_area.PAPERS)
