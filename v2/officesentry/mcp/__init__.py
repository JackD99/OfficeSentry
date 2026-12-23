"""The parts of the MCP server that don't need a web request: the protocol's messages (``protocol.py``), the
tools it offers (``tools.py``) and how an answer is made safe and small enough to hand over (``content.py``).

MCP (Model Context Protocol) is how AI assistants use other software. The endpoint is ``web/mcp.py`` (``POST
/mcp``): a request signs in with the same personal access token as the read-only API, and each tool answers
with what that API gives its owner. Nothing here writes to a client's tenant or to Office Sentry, fetches an
address or reads a file.
"""
