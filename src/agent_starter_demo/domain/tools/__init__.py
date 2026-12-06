"""Tool contracts: how a tool reports failure, describes itself, and is selected.

All of it is text, enums and predicates — no LangChain tool objects, no MCP
client. Building the MCP wire payload needs no MCP SDK, only a dict of the right
shape, which is why ``ToolResultEnvelope.to_mcp_payload`` lives here.
"""
