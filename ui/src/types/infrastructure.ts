/**
 * TypeScript types for the Infrastructure Management module.
 */

/**
 * Active backend for the Infrastructure module. `disabled` means neither
 * router will accept requests; `docker` and `k8s` are mutually exclusive.
 */
export type InfrastructureMode = "disabled" | "docker" | "k8s";

/**
 * Infrastructure module status response.
 */
export interface InfrastructureStatus {
  mode: InfrastructureMode;
  enabled: boolean;
  docker_available: boolean;
  docker_version: string | null;
  k8s_available: boolean;
  k8s_version: string | null;
}

// ============================================================================
// K8s mode types
// ============================================================================

export interface K8sNamespace {
  name: string;
  status: string;
  age_seconds: number;
  labels: Record<string, string>;
}

export interface K8sNamespaceListResponse {
  namespaces: K8sNamespace[];
  count: number;
}

export interface K8sNode {
  name: string;
  status: string;
  roles: string[];
  age_seconds: number;
  internal_ip: string | null;
  kubelet_version: string | null;
  os_image: string | null;
  kernel_version: string | null;
  container_runtime: string | null;
  capacity_cpu: string | null;
  capacity_memory: string | null;
  allocatable_cpu: string | null;
  allocatable_memory: string | null;
}

export interface K8sNodeListResponse {
  nodes: K8sNode[];
  count: number;
}

/** One real filesystem on a node (node-exporter via Prometheus). */
export interface NodeDrive {
  device: string;
  mountpoint: string;
  fstype: string;
  size_bytes: number;
  used_bytes: number;
  avail_bytes: number;
  used_percent: number;
}

/** Per-node drive inventory keyed by node name; `available` is false when
 * Prometheus/node-exporter is unreachable. */
export interface NodeStorageResponse {
  available: boolean;
  nodes: Record<string, NodeDrive[]>;
}

export interface K8sDeployment {
  name: string;
  namespace: string;
  replicas_desired: number;
  replicas_ready: number;
  replicas_available: number;
  replicas_unavailable: number;
  strategy: string;
  age_seconds: number;
  images: string[];
}

export interface K8sDeploymentListResponse {
  deployments: K8sDeployment[];
  count: number;
}

export interface K8sPodSummary {
  name: string;
  namespace: string;
  status: string;
  phase: string;
  ready: string; // "1/1"
  restart_count: number;
  age_seconds: number;
  node: string | null;
  pod_ip: string | null;
  containers: number;
}

export interface K8sPodListResponse {
  pods: K8sPodSummary[];
  count: number;
}

export interface K8sContainerStatus {
  name: string;
  image: string;
  ready: boolean;
  restart_count: number;
  state: string;
  state_reason: string | null;
}

export interface K8sPodCondition {
  type: string;
  status: string;
  reason: string | null;
  message: string | null;
  last_transition: string | null;
}

export interface K8sPodDetails extends K8sPodSummary {
  container_statuses: K8sContainerStatus[];
  init_container_statuses: K8sContainerStatus[];
  conditions: K8sPodCondition[];
  labels: Record<string, string>;
  annotations: Record<string, string>;
  node_selector: Record<string, string>;
  qos_class: string | null;
  start_time: string | null;
}

export interface K8sPodLogsResponse {
  namespace: string;
  pod: string;
  container: string | null;
  logs: string;
  lines: number;
}

/**
 * Docker Compose stack summary.
 */
export interface DockerStack {
  name: string;
  services_count: number;
  running_count: number;
  status: "running" | "partial" | "stopped";
}

/**
 * Response for listing Docker stacks.
 */
export interface StackListResponse {
  stacks: DockerStack[];
  count: number;
}

/**
 * Container summary for list views.
 */
export interface ContainerSummary {
  id: string;
  name: string;
  image: string;
  status: "running" | "exited" | "paused" | "restarting" | "created" | "removing" | "dead";
  state: string;
  created_at: string;
  started_at: string | null;
  stack: string | null;
  service: string | null;
  ports: string[];
  health: "healthy" | "unhealthy" | "starting" | null;
}

/**
 * Response for listing containers.
 */
export interface ContainerListResponse {
  containers: ContainerSummary[];
  count: number;
}

/**
 * Container resource statistics.
 */
export interface ContainerStats {
  cpu_percent: number;
  memory_usage_mb: number;
  memory_limit_mb: number;
  memory_percent: number;
}

/**
 * Detailed container information including networks, volumes, and environment.
 */
export interface ContainerDetails extends ContainerSummary {
  networks: string[];
  volumes: string[];
  environment: string[]; // Sanitized (secrets hidden)
  stats: ContainerStats | null;
}

/**
 * Response for container logs.
 */
export interface ContainerLogsResponse {
  container_id: string;
  container_name: string;
  logs: string;
  lines: number;
}

// ============================================================================
// Phase 2: Container Control Types
// ============================================================================

/**
 * Response for container control actions (start/stop/restart).
 */
export interface ContainerActionResponse {
  success: boolean;
  container_id: string;
  container_name: string;
  action: "started" | "stopped" | "restarted";
  message: string;
  previous_state?: string;
  current_state?: string;
}

/**
 * Result for a single container in stack operations.
 */
export interface ContainerActionResult {
  container_id: string;
  container_name: string;
  success: boolean;
  action: string;
  message: string;
  previous_state?: string;
  current_state?: string;
}

/**
 * Response for stack control actions.
 */
export interface StackActionResponse {
  success: boolean;
  stack_name: string;
  action: string;
  results: ContainerActionResult[];
  message: string;
}

/**
 * Response for protected containers list.
 */
export interface ProtectedContainersResponse {
  containers: string[];
  count: number;
}

/**
 * Container action type for UI components.
 */
export type ContainerAction = "start" | "stop" | "restart";
