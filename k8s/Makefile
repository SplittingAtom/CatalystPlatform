REGISTRY := $(shell kubectl get svc registry -n catalyst -o jsonpath='{.spec.clusterIP}' 2>/dev/null || echo "localhost"):30500
TAG ?= latest
NAMESPACE := catalyst
ROOT := $(shell dirname $(CURDIR))
KUBECTL := sudo kubectl

.PHONY: help
help: ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | sort | awk 'BEGIN {FS = ":.*?## "}; {printf "\033[36m%-25s\033[0m %s\n", $$1, $$2}'

# =============================================================================
# Phase 0: Cluster Preparation
# =============================================================================

.PHONY: phase0
phase0: namespace registry configmaps ## Phase 0: Namespace, registry, ConfigMaps

.PHONY: namespace
namespace: ## Create catalyst namespace
	$(KUBECTL) apply -f namespace.yaml

.PHONY: registry
registry: namespace ## Deploy container registry
	$(KUBECTL) apply -f registry/

.PHONY: configmaps
configmaps: namespace configmap-postgres-init configmap-supabase-init ## Create all ConfigMaps
	# prometheus-config is now managed by the observability sub-chart of the
	# deploy/catalyst Helm umbrella chart (spec 1f94d8b3 T5). Do not apply it here.
	$(KUBECTL) apply -f configmaps/alertmanager-config.yaml

.PHONY: configmap-postgres-init
configmap-postgres-init: ## Create Iceberg catalog DB init ConfigMap
	$(KUBECTL) create configmap postgres-init \
		--namespace=$(NAMESPACE) \
		--from-file=$(ROOT)/docker/postgres/init/ \
		--dry-run=client -o yaml | $(KUBECTL) apply -f -

.PHONY: configmap-supabase-init
configmap-supabase-init: ## Create Supabase app DB init ConfigMap
	$(KUBECTL) create configmap supabase-init \
		--namespace=$(NAMESPACE) \
		--from-file=$(ROOT)/docker/supabase/init/ \
		--dry-run=client -o yaml | $(KUBECTL) apply -f -

.PHONY: copy-tls
copy-tls: namespace ## Copy wildcard TLS secret to catalyst namespace
	$(KUBECTL) get secret wildcard-atom-splittingatom-io-tls -n kube-system -o yaml \
		| sed 's/namespace: kube-system/namespace: $(NAMESPACE)/' \
		| sed 's/name: wildcard-atom-splittingatom-io-tls/name: wildcard-atom-tls/' \
		| $(KUBECTL) apply -f -

.PHONY: secrets
secrets: ## Apply secrets (edit catalyst-secrets.yaml first!)
	@test -f secrets/catalyst-secrets.yaml || (echo "ERROR: Copy secrets/catalyst-secrets.yaml.template to secrets/catalyst-secrets.yaml and fill in values" && exit 1)
	$(KUBECTL) apply -f secrets/catalyst-secrets.yaml

# =============================================================================
# Phase 1: Databases
# =============================================================================

.PHONY: phase1
phase1: ## Phase 1: Deploy databases
	$(KUBECTL) apply -f data/postgres.yaml
	$(KUBECTL) apply -f data/postgres-networkpolicy.yaml
	$(KUBECTL) apply -f system/supabase-db.yaml
	$(KUBECTL) apply -f system/supabase-db-networkpolicy.yaml
	$(KUBECTL) apply -f data/valkey.yaml
	$(KUBECTL) apply -f data/valkey-networkpolicy.yaml
	@echo "Waiting for databases to be ready..."
	$(KUBECTL) wait --for=condition=ready pod -l app.kubernetes.io/name=postgres -n $(NAMESPACE) --timeout=120s
	$(KUBECTL) wait --for=condition=ready pod -l app.kubernetes.io/name=supabase-db -n $(NAMESPACE) --timeout=120s
	$(KUBECTL) wait --for=condition=ready pod -l app.kubernetes.io/name=valkey -n $(NAMESPACE) --timeout=120s
	KUBECTL="$(KUBECTL)" $(ROOT)/scripts/db/catalog-roles.sh
	@echo "All databases are ready."

# =============================================================================
# Phase 2: Auth + Supporting Services
# =============================================================================

.PHONY: phase2
phase2: ## Phase 2: Deploy auth and supporting services
	$(KUBECTL) apply -f system/supabase-auth.yaml
	$(KUBECTL) apply -f system/shield.yaml
	$(KUBECTL) apply -f observability/postgres-exporters.yaml

# =============================================================================
# Phase 3: Build & Push Images
# =============================================================================

.PHONY: build-all
build-all: build-api build-ui build-flight build-shield build-terminal ## Build all images

.PHONY: build-api
build-api: ## Build API image
	cd $(ROOT) && docker build -t $(REGISTRY)/catalyst/api:$(TAG) -f Dockerfile .

.PHONY: build-ui
build-ui: ## Build UI image (set SUPABASE_ANON_KEY env var; context = repo root for workspace packages)
	cd $(ROOT) && docker build \
		--build-arg NEXT_PUBLIC_API_URL=https://catalyst-api.atom.splittingatom.io \
		--build-arg NEXT_PUBLIC_RUST_API_URL=https://catalyst-flight.atom.splittingatom.io \
		--build-arg NEXT_PUBLIC_SUPABASE_URL=https://catalyst-api.atom.splittingatom.io \
		--build-arg NEXT_PUBLIC_SUPABASE_ANON_KEY=$${SUPABASE_ANON_KEY} \
		-f ui/Dockerfile -t $(REGISTRY)/catalyst/ui:$(TAG) .

.PHONY: build-workspaces-app
build-workspaces-app: ## Build Workspaces app image (context = repo root)
	cd $(ROOT) && docker build -f apps/workspaces/Dockerfile -t $(REGISTRY)/catalyst/workspaces-app:$(TAG) .

.PHONY: build-bff
build-bff: ## Build Workspaces BFF image
	cd $(ROOT) && docker build -t $(REGISTRY)/catalyst/workspaces-bff:$(TAG) ./services/workspaces

.PHONY: build-flight
build-flight: ## Build Rust Flight image
	cd $(ROOT) && docker build -t $(REGISTRY)/catalyst/flight-rust:$(TAG) -f rust-flight/Dockerfile ./rust-flight

.PHONY: build-shield
build-shield: ## Build Shield image
	cd $(ROOT) && docker build -t $(REGISTRY)/catalyst/shield:$(TAG) ./shield

.PHONY: build-terminal
build-terminal: ## Build Terminal image
	cd $(ROOT) && docker build -t $(REGISTRY)/catalyst/terminal:$(TAG) -f docker/terminal/Dockerfile ./docker/terminal

.PHONY: push-all
push-all: ## Push all images to registry
	docker push $(REGISTRY)/catalyst/api:$(TAG)
	docker push $(REGISTRY)/catalyst/ui:$(TAG)
	docker push $(REGISTRY)/catalyst/flight-rust:$(TAG)
	docker push $(REGISTRY)/catalyst/shield:$(TAG)
	docker push $(REGISTRY)/catalyst/terminal:$(TAG)

# =============================================================================
# Phase 4: Application Tier
# =============================================================================

.PHONY: phase4
phase4: ## Phase 4: Deploy application services
	$(KUBECTL) apply -f system/api.yaml
	$(KUBECTL) apply -f system/scheduler-worker.yaml
	$(KUBECTL) apply -f data/flight-rust.yaml
	$(KUBECTL) apply -f system/terminal.yaml
	$(KUBECTL) apply -f frontend/ui.yaml

# =============================================================================
# Phase 5: Observability
# =============================================================================

.PHONY: phase5
phase5: ## Phase 5: Deploy observability stack
	# Prometheus + Grafana + kube-state-metrics are now managed by the
	# observability sub-chart (deploy/catalyst, spec 1f94d8b3 T5):
	#   helm upgrade --install catalyst deploy/catalyst -n catalyst -f secrets.values.yaml
	$(KUBECTL) apply -f observability/alertmanager.yaml
	$(KUBECTL) apply -f observability/node-exporter.yaml

# =============================================================================
# Phase 6: Ingress
# =============================================================================

.PHONY: phase6
phase6: ## Phase 6: Deploy ingress
	$(KUBECTL) apply -f ingress/catalyst-ingress.yaml

# =============================================================================
# Full Deploy
# =============================================================================

.PHONY: deploy-all
deploy-all: phase0 copy-tls secrets phase1 phase2 phase4 phase5 phase6 ## Deploy everything (images must be built first)

# =============================================================================
# Utilities
# =============================================================================

.PHONY: status
status: ## Show all catalyst pods
	$(KUBECTL) get pods -n $(NAMESPACE) -o wide

.PHONY: logs
logs: ## Show logs for a pod (usage: make logs POD=api)
	$(KUBECTL) logs -n $(NAMESPACE) -l app.kubernetes.io/name=$(POD) --tail=100 -f

.PHONY: restart
restart: ## Restart a deployment (usage: make restart POD=api)
	$(KUBECTL) rollout restart deployment/$(POD) -n $(NAMESPACE)

.PHONY: delete-all
delete-all: ## Delete entire catalyst namespace (DESTRUCTIVE)
	@echo "This will delete ALL catalyst resources. Press Ctrl+C to cancel..."
	@sleep 5
	$(KUBECTL) delete namespace $(NAMESPACE)
