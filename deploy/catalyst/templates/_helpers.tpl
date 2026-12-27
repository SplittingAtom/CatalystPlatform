{{/* Standard labels, matching the k8s/system manifest conventions. */}}
{{- define "catalyst.models.labels" -}}
app.kubernetes.io/name: {{ .Values.models.serviceName }}
app.kubernetes.io/component: model-gateway
app.kubernetes.io/part-of: catalyst
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end }}

{{/*
Image ref for the services that run the shared api image. With a digest it
renders repository@digest (how the live deployments are pinned, the tag is
ignored); without one it falls back to repository:tag.
Usage: {{ include "catalyst.apiImage" .Values.serving.image }}
*/}}
{{- define "catalyst.apiImage" -}}
{{- if .digest -}}
{{ .repository }}@{{ .digest }}
{{- else -}}
{{ .repository }}:{{ .tag }}
{{- end -}}
{{- end }}

{{/* Image ref pinned by tag AND digest (forgejo convention). */}}
{{- define "catalyst.models.image" -}}
{{- with .Values.models.image -}}
{{ .repository }}:{{ .tag }}{{ if .digest }}@{{ .digest }}{{ end }}
{{- end -}}
{{- end }}

{{/* Name of the Secret holding OLLAMA_CLOUD_API_KEY + LITELLM_MASTER_KEY. */}}
{{- define "catalyst.models.secretName" -}}
{{- if .Values.models.provider.existingSecret -}}
{{ .Values.models.provider.existingSecret }}
{{- else -}}
{{ .Values.models.serviceName }}-secrets
{{- end -}}
{{- end }}

{{/* External hostname for the gateway. */}}
{{- define "catalyst.models.host" -}}
{{ .Values.models.subdomain }}.{{ .Values.global.domain }}
{{- end }}

{{/* Observability sub-chart labels (spec 1f94d8b3 D17/D20). */}}
{{- define "catalyst.observability.labels" -}}
app.kubernetes.io/part-of: catalyst
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end }}

{{/* Grafana external hostname. */}}
{{- define "catalyst.grafana.host" -}}
{{ .Values.observability.grafana.subdomain }}.{{ .Values.global.domain }}
{{- end }}

{{/* App base domain: app.foundry.<domain> (apps live at <sub>.<this>). */}}
{{- define "catalyst.apps.baseDomain" -}}
{{ .Values.apps.baseDomain }}.{{ .Values.global.domain }}
{{- end }}
