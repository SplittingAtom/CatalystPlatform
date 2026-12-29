"""Sign-in for the MCP servers: Catalyst as an OAuth 2.1 authorization server.

Spec ``docs/specs/mcp-sign-in.md`` (CAT-354..361). Modules:

* ``tokens``      opaque code and token values: prefixes, generation, hashing
* ``models``      immutable value types
* ``repository``  all SQL (schema-qualified ``public.*``)

Codes and tokens exist in plain form only in the response that hands them out.
Nothing here stores or logs one; audit details carry ids and codes only.
"""
