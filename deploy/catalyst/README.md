# Catalyst umbrella chart

The single Helm umbrella chart for the Catalyst platform (Design Decision 10).
First templated service: the **Model Gateway** (`catalyst-models`) — a stock
LiteLLM proxy, headless (admin UI disabled), fronting Ollama Cloud behind four
stable aliases.

Services still deployed from raw manifests in `k8s/` migrate here
incrementally; the chart installs into the existing `catalyst` namespace and
coexists with them.

## Install / upgrade

Secrets never live in tracked values. Create a local override (gitignored):

```yaml
# secrets.values.yaml — DO NOT COMMIT
models:
  provider:
    apiKey: "<ollama cloud api key>"
  masterKey: "sk-<litellm master key>"
```

```bash
helm upgrade --install catalyst deploy/catalyst \
  -n catalyst \
  -f secrets.values.yaml
```

Alternatively pre-create a Secret with keys `OLLAMA_CLOUD_API_KEY` and
`LITELLM_MASTER_KEY`, then set `models.provider.existingSecret`.

On the cluster: `sudo helm --kubeconfig /etc/rancher/k3s/k3s.yaml ...`

## Model Gateway surfaces

| Surface | URL |
|---------|-----|
| OpenAI-compatible | `http://catalyst-models/v1` (in-cluster), `https://models.atom.splittingatom.io/v1` |
| Anthropic-format | `.../v1/messages` on the same hosts |

Aliases: `catalyst/fast`, `catalyst/reasoning`, `catalyst/code`,
`catalyst/embed` (dark unless a local embedding provider is configured —
Ollama Cloud serves no embedding models). Raw Ollama Cloud model names pass
through unchanged. State (virtual keys) lives in the `models` schema of the
shared Supabase app DB.

## Hardening flags (both default off)

- `cache.enabled=true` — LiteLLM exact-match response caching on the existing
  in-cluster Valkey.
- `network.restrict_model_egress=true` — deny-with-allowlist egress
  NetworkPolicy in every workspace namespace (label
  `app.kubernetes.io/component=workspace`); allows DNS/kube-system,
  intra-namespace, the catalyst namespace (gateway included) and Isotope
  databases (namespaces labelled `isotope.splittingatom.io/project`, port 5432), denies
  direct internet egress. Applied to namespaces existing at upgrade time
  (Helm `lookup`); creation-time stamping arrives with phase-2 compute
  integration.
