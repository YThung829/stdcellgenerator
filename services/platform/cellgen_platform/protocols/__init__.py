"""Standard agent protocols over the Action API (docs/agent-protocols.md).

* ``agui``  -- AG-UI (https://docs.ag-ui.com): a run streamed as SSE events.
* ``a2a``   -- A2A v0.3 (https://a2a-protocol.org): agent card + JSON-RPC tasks.
* ``common`` -- the episode snapshot, result files and run helpers both share.

MCP lives in ``cellgen_platform.mcp_server``. All three go through
``ActionService``: no protocol has its own write path.
"""
