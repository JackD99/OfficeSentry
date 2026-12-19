"""The read-only API's parts that don't need a web request: personal access tokens (``tokens.py``) and the
OpenAPI document (``spec.py``).

The API itself is ``web/api.py`` (``/api/v1/...``, GET only, JSON), signed in by ``web/bearer.py``: a token
stands for the person who made it, and every request goes through the same ``@needs`` capabilities and
``tenant_or_404`` client checks as that person's pages, as they are at that moment. Nothing here writes to a
client's tenant, and nothing in the API hands out a secret, key, certificate, token or issued report file.
"""
