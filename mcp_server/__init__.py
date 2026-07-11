"""Catalyst MCP server — agent-native access to the datalake.

A thin, stateless proxy over the existing REST API: every tool forwards
the caller's credentials (X-API-Key / Authorization) to the API, where
all authorization (stream GBAC, subscription ownership, query access)
already lives. The MCP layer holds no Valkey/S3/DB credentials.

Mounted at /mcp on the API process (gated by the mcp_enabled feature
flag); ``python -m mcp_server.main`` runs it standalone.
"""
