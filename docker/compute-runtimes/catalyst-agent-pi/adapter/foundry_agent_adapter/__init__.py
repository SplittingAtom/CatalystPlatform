"""foundry-agent-adapter — the in-pod Foundry Agent Protocol server for the
catalyst-agent-pi Runtime (Catalyst Agents spec fc2ee8af, D1/D3).

Phase-1 ticket e6cf22fd ships the image substrate: Pi configuration rendered
from the env compute injects at spin-up, a Pi version probe, and ``/healthz``.
The Pi RPC driver (1b39b744) and the session routes (cc1ee5af) build on it.
"""

__version__ = "0.1.0"
