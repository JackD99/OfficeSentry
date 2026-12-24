"""One record per client in the MSP's own Hudu or IT Glue, saying how that client's Microsoft 365 is set up.

An admin connects one of the two under Settings, Hudu and IT Glue (``web/documentation.py``), matches clients to
companies there, and switches it on client by client after seeing what the record will say. Off until then.

* ``content.py``: what a record says. The columns are an allow list, and findings, passwords and keys are never on it.
* ``settings.py``: the connection, and which company each client is matched to (migration 0085).
* ``tools.py``: the two services. Every request goes through one guarded call that only takes the methods and paths on
  its list, only reaches the address an admin chose, and never follows a redirect.
"""
