"""Compute (Workspaces) module.

Ports CribPOC (https://github.com/cpv0310/CribPOC) into Catalyst:
on-demand Kubernetes-backed developer workspaces (Jupyter, code-server,
Marimo, Langflow, custom runtimes) with package bundles, git repos,
templates, and Kaniko-built images.

State is normalized into the Supabase App DB (see
docker/supabase/init/18-compute-schema.sql). Each workspace runs in its own
Kubernetes namespace (``catalyst-ws-<slug>``) with hard cluster-level
isolation; deleting the workspace is a single namespace delete.

Public surface:

- :class:`core.compute.k8s_client.K8sClient` — async k8s operations wrapper
- :mod:`core.compute.names` — naming conventions for k8s objects
- :class:`core.compute.config.ComputeSettings` — env-driven config
"""

from core.compute.config import ComputeSettings, get_compute_settings

__all__ = ["ComputeSettings", "get_compute_settings"]
