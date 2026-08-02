"""Reserved env-var registry — the single source of truth for names the
platform injects itself.

Read by BOTH:
  * the write-validator — creating an admin var whose key is reserved is
    rejected at write time (422), never a silent overwrite; and
  * the resolver / effective view — the system tier is surfaced by NAME so
    admins can see (but not shadow) what the platform manages.

There is deliberately NO bring-your-own-provider-key path: the Model
Gateway keys are reserved and cannot be overridden by an admin var.

This registry must move in lockstep with the system-injected env in
``core/compute/provisioner.py`` (``_lake_env`` / ``_model_env`` / the
workspace-token + packages vars). If a new system var is injected there,
add it here too.
"""

from __future__ import annotations

# Exact names that are reserved for writes but are not covered by a prefix.
# The Model Gateway keys (there is no BYO-provider-key path).
_RESERVED_EXACT: frozenset[str] = frozenset(
    {
        "OPENAI_BASE_URL",
        "OPENAI_API_KEY",
        "ANTHROPIC_BASE_URL",
        "ANTHROPIC_AUTH_TOKEN",
    }
)

# Whole prefixes reserved for writes. ``CATALYST_`` covers the lake-credential
# variable names (CATALYST_API_URL / CATALYST_API_KEY / CATALYST_ICEBERG_URI)
# and CATALYST_MODELS_URL.
_RESERVED_PREFIXES: tuple[str, ...] = ("CATALYST_",)

# Every name the provisioner may inject as an explicit ``env`` entry, listed
# for the effective view's system tier. A superset of the write-reserved set:
# WORKSPACE_* and PYTHONPATH are system-injected and always win structurally
# (explicit env beats envFrom) even though they are not blocked at write.
_SYSTEM_TIER_NAMES: tuple[str, ...] = (
    "WORKSPACE_SLUG",
    "WORKSPACE_ACCESS_TOKEN",
    "CATALYST_RUNTIME",
    "CATALYST_EDITOR_PORT",
    "CATALYST_API_URL",
    "CATALYST_API_KEY",
    "CATALYST_ICEBERG_URI",
    "CATALYST_MODELS_URL",
    "CATALYST_MCP_URL",
    "CATALYST_FOUNDRY_API_URL",
    # Headless Agent Runtime spawn contract (spec 0caa3c5e P1). Injected as
    # explicit env for batch agents; CATALYST_*-reserved so an admin var can
    # never shadow the prompt, timeout, or passthrough ids.
    # Model Serving instance tokens (spec fb278c86 phase 3) — kept in
    # lockstep with provisioner._serving_env.
    "CATALYST_SERVING_URL",
    "CATALYST_SERVING_TOKEN",
    "CATALYST_AGENT_PROMPT",
    "CATALYST_AGENT_PROMPT_FILE",
    "CATALYST_AGENT_TIMEOUT",
    "CATALYST_REACTION_ID",
    "CATALYST_CORRELATION_ID",
    "OPENAI_BASE_URL",
    "OPENAI_API_KEY",
    "ANTHROPIC_BASE_URL",
    "ANTHROPIC_AUTH_TOKEN",
    "PYTHONPATH",
)


def is_reserved(key: str) -> bool:
    """True if ``key`` may not be created as an admin var. Case-sensitive."""
    if key in _RESERVED_EXACT:
        return True
    return any(key.startswith(prefix) for prefix in _RESERVED_PREFIXES)


def reserved_reason(key: str) -> "str | None":
    """A human-readable reason naming the registry, or ``None`` if allowed."""
    if key in _RESERVED_EXACT:
        return (
            f"'{key}' is a reserved system-injected key (Model Gateway) and "
            "cannot be set as an environment variable."
        )
    for prefix in _RESERVED_PREFIXES:
        if key.startswith(prefix):
            return (
                f"keys starting with '{prefix}' are reserved for "
                "system-injected variables and cannot be set."
            )
    return None


def system_tier_names() -> tuple[str, ...]:
    """The names surfaced in the effective view's system tier (no values)."""
    return _SYSTEM_TIER_NAMES
