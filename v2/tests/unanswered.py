"""A collection in which Microsoft doesn't answer, or refuses, some of what's asked (at the HTTP level)."""

import re

import responses
from responses.registries import FirstMatchRegistry

from officesentry import store
from officesentry.graph import GraphClient
from officesentry.worker import execute_run
from tests.seed import mock_tenant

ERRORS = {503: "ServiceUnavailable", 429: "TooManyRequests", 404: "itemNotFound", 423: "notAllowed"}


def collect(db, tenant_id: int, collector: str, broken: str = "", status: int = 503):
    """Collect once with ``status`` as the answer to every address ``broken`` matches. Returns the run."""

    class Answers(FirstMatchRegistry):
        def find(self, request):
            if broken and re.search(broken, request.url):
                said = {"error": {"code": ERRORS[status], "message": "No"}}
                return responses.Response(request.method, request.url, json=said, status=status), []
            return super().find(request)

    with responses.RequestsMock(assert_all_requests_are_fired=False, registry=Answers) as rsps:
        mock_tenant(rsps)
        store.enqueue_run(db, tenant_id, collector)
        execute_run(db, store.claim_next_run(db), lambda *_: GraphClient(lambda: "t", sleep=lambda s: None))
    return store.latest_run(db, tenant_id, collector)
