/**
 * TypeScript types for the Infrastructure Management module.
 */

/**
 * Infrastructure module status response.
 */
export interface InfrastructureStatus {
  enabled: boolean;
  docker_available: boolean;
  docker_version: string | null;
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
