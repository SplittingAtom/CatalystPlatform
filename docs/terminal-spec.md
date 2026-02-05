# Terminal Module Specification

## Overview

Add a browser-based terminal to the Catalyst UI that connects to a dedicated Linux Docker container. The container ships with the Claude CLI pre-installed and configured to interact with Catalyst's REST APIs. This module is the foundation for agent-assisted workflows in Catalyst.

---

## Motivation

Users currently interact with Catalyst through the UI or direct API calls. A built-in terminal with Claude CLI enables:

- **AI-assisted data operations**: Claude can help users write queries, debug pipelines, explore catalog metadata, and automate repetitive tasks via the Catalyst API
- **Scriptable workflows**: Users can write and run shell scripts that orchestrate Catalyst operations
- **Agent foundation**: The terminal container serves as the runtime environment for future autonomous agents that perform complex multi-step data tasks

---

## Architecture

```
┌──────────────────────────────────────────────────────────────────────┐
│                         Catalyst UI (Next.js)                        │
│                                                                      │
│  ┌─────────────────────────────────────────────────────────────────┐ │
│  │  Terminal Panel (xterm.js)                                      │ │
│  │  - WebSocket connection to proxy                                │ │
│  │  - Theme-aware (light/dark/tokyo-night)                         │ │
│  │  - Resizable panel                                              │ │
│  └──────────────────────────┬──────────────────────────────────────┘ │
└─────────────────────────────┼────────────────────────────────────────┘
                              │ WebSocket (wss://)
                              ▼
┌──────────────────────────────────────────────────────────────────────┐
│                    Python API (FastAPI :8000)                         │
│                                                                      │
│  /api/terminal/ws  ─── JWT auth ─── WebSocket proxy ──┐             │
│  /api/terminal/sessions ─── Session management         │             │
└────────────────────────────────────────────────────────┼─────────────┘
                                                         │ WebSocket
                                                         ▼
┌──────────────────────────────────────────────────────────────────────┐
│              Terminal Container (catalyst-terminal)                   │
│              Debian Bookworm Slim                                     │
│                                                                      │
│  ┌──────────┐    ┌───────────┐    ┌──────────────────────────┐      │
│  │  ttyd     │    │ Claude CLI│    │ Pre-installed tools      │      │
│  │  :7681    │    │ (claude)  │    │ bash, curl, jq, python3  │      │
│  └──────────┘    └───────────┘    │ git, vim, ripgrep        │      │
│                                    └──────────────────────────┘      │
│  Volumes:                                                            │
│    ./terminal:/home/catalyst/terminal   (working directory)          │
│                                                                      │
│  Network: catalyst-network (access to all services)                  │
│  Env: CATALYST_API_URL, ANTHROPIC_API_KEY, JWT tokens               │
└──────────────────────────────────────────────────────────────────────┘
```

### Component Responsibilities

| Component | Responsibility |
|-----------|---------------|
| **xterm.js (UI)** | Terminal rendering, keyboard input, theme integration |
| **Python API proxy** | JWT authentication, WebSocket relay, session lifecycle |
| **ttyd (container)** | PTY management, shell process, WebSocket server |
| **Claude CLI (container)** | AI-assisted shell with Catalyst API knowledge |

### Why Proxy Through the Python API?

- **Authentication**: Reuses existing JWT/API key auth — no separate auth for the terminal container
- **Access control**: Terminal access governed by GBAC permissions like other modules
- **No exposed ports**: The terminal container has no host port bindings; only reachable via the API
- **Audit trail**: All terminal session creation/destruction logged through the existing audit system
- **CORS simplicity**: The UI already talks to the API; no additional origin configuration needed

---

## Docker Container

### Image: `catalyst-terminal`

**Base**: `debian:bookworm-slim` (consistent with Rust Flight container)

**Dockerfile**: `docker/terminal/Dockerfile`

```dockerfile
FROM debian:bookworm-slim

# System packages
RUN apt-get update && apt-get install -y --no-install-recommends \
    bash \
    curl \
    wget \
    jq \
    git \
    vim-tiny \
    python3 \
    python3-pip \
    ca-certificates \
    openssh-client \
    ripgrep \
    less \
    && rm -rf /var/lib/apt/lists/*

# Install Node.js (required for Claude CLI)
RUN curl -fsSL https://deb.nodesource.com/setup_22.x | bash - \
    && apt-get install -y nodejs \
    && rm -rf /var/lib/apt/lists/*

# Install ttyd for WebSocket terminal access
RUN curl -fsSL -o /usr/local/bin/ttyd \
    https://github.com/tsl0922/ttyd/releases/latest/download/ttyd.x86_64 \
    && chmod +x /usr/local/bin/ttyd

# Install Claude CLI
RUN npm install -g @anthropic-ai/claude-code

# Create non-root user
RUN useradd -m -s /bin/bash -u 1000 catalyst

# Working directory
RUN mkdir -p /home/catalyst/terminal && chown catalyst:catalyst /home/catalyst/terminal

USER catalyst
WORKDIR /home/catalyst/terminal

# Default: start ttyd bound to all interfaces, no auth (API proxy handles auth)
ENTRYPOINT ["ttyd", "--writable", "--port", "7681", "--interface", "0.0.0.0", "bash", "-l"]
```

### docker-compose.yml Addition

```yaml
  terminal:
    build:
      context: .
      dockerfile: docker/terminal/Dockerfile
    container_name: catalyst-terminal
    restart: unless-stopped
    networks:
      - catalyst-network
    volumes:
      - ./terminal:/home/catalyst/terminal
    environment:
      - CATALYST_API_URL=http://api:8000
      - CATALYST_RUST_URL=http://catalyst-flight-rust:8817
      - ANTHROPIC_API_KEY=${ANTHROPIC_API_KEY}
      - TERM=xterm-256color
    extra_hosts:
      - "api:host-gateway"
    healthcheck:
      test: ["CMD", "curl", "-f", "http://localhost:7681/"]
      interval: 10s
      timeout: 5s
      retries: 3
```

**Key decisions**:
- No host port binding — only accessible via `catalyst-network`
- `extra_hosts` maps `api` to host-gateway (same pattern as Rust Flight)
- `ANTHROPIC_API_KEY` sourced from `.env` (user provides their own key)
- Single volume mount for the `/terminal` working directory
- ttyd `--writable` flag allows input (default is read-only)

### `/terminal` Directory

Created at the Catalyst project root. Contains:

```
terminal/
├── CLAUDE.md          # Claude CLI context file (API docs, examples)
├── scripts/           # Pre-built helper scripts
│   ├── query.sh       # Execute SQL queries via API
│   ├── catalog.sh     # Browse catalog metadata
│   └── ingest.sh      # Upload data files
└── workspace/         # User working area
```

**`terminal/CLAUDE.md`** — Gives Claude knowledge of the Catalyst environment:

```markdown
# Catalyst Terminal Environment

You are running inside the Catalyst Data Platform terminal container.
You have access to the Catalyst REST API and can help users manage their data lake.

## API Access

- **REST API**: $CATALYST_API_URL (default: http://api:8000)
- **Rust Data Plane**: $CATALYST_RUST_URL (default: http://catalyst-flight-rust:8817)
- **API Docs**: $CATALYST_API_URL/docs

## Common Operations

### Execute a SQL query
curl -s "$CATALYST_API_URL/query/execute" \
  -H "Content-Type: application/json" \
  -d '{"query": "SELECT * FROM baseball.mlb.batting LIMIT 5"}' | jq

### List namespaces
curl -s "$CATALYST_API_URL/catalog/namespaces" | jq

### List tables in a namespace
curl -s "$CATALYST_API_URL/catalog/{catalog}/{namespace}/tables" | jq

### Get table schema
curl -s "$CATALYST_API_URL/catalog/{catalog}/{namespace}/{table}/schema" | jq

### Ingest a CSV file
curl -s "$CATALYST_API_URL/ingestion/upload" \
  -F "file=@/home/catalyst/terminal/data.csv" \
  -F "catalog=sandbox" \
  -F "namespace=test" \
  -F "table=my_table"

## File System

- /home/catalyst/terminal — Mounted from host, persists across restarts
- /home/catalyst/terminal/scripts — Pre-built helper scripts
- /home/catalyst/terminal/workspace — User working area

## Guidelines

- Always use the API endpoints above to interact with Catalyst
- Data files in /home/catalyst/terminal/ can be ingested via the API
- Query results come back as JSON with schema, data, and row_count fields
- Use jq for parsing JSON responses
- The /terminal directory is mounted from the host — files persist across container restarts
```

---

## Python API: WebSocket Proxy

### New Module: `api/routes/terminal.py`

**Endpoints**:

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/api/terminal/ws` | WebSocket | Authenticated WebSocket proxy to ttyd |
| `/api/terminal/status` | GET | Container health and session info |

### WebSocket Proxy Flow

```
1. UI opens WebSocket to /api/terminal/ws?token=<jwt>
2. API validates JWT token
3. API checks user has terminal module permission
4. API opens WebSocket to ttyd at ws://terminal:7681/ws
5. API relays frames bidirectionally (UI ↔ ttyd)
6. On disconnect from either side, close both connections
```

### Implementation Notes

- Use `websockets` or `httpx` async WebSocket client to connect to ttyd
- FastAPI's native WebSocket support for the client-facing side
- ttyd uses a custom protocol: first byte of each message is an ASCII command character
  - `'0'` (0x30): Input (client → server) / Output (server → client)
  - `'1'` (0x31): Resize (client → server, JSON `{columns, rows}`) / Window title (server → client)
  - `'2'` (0x32): Auth token (client → server) / Options (server → client)
- The proxy handles the ttyd auth handshake (`{"AuthToken": ""}`) then relays transparently

### Permission Model

Add `terminal` as a new module in the GBAC permission system:

```python
# In the Module enum / permission matrix
"terminal": AccessLevel  # "none", "reader" (view-only), "contributor" (interactive)
```

- **reader**: Can open terminal in read-only mode (observe agent sessions)
- **contributor**: Full interactive terminal access

---

## UI Component

### Placement

The terminal button sits in the header's right section, between the API status indicator and the User menu:

```
... [Storage] [API Online] [>_] [User ▾] [☀/☽/✦]
                            ^^^
                        Terminal button
```

**Icon**: `Terminal` from lucide-react (`<Terminal className="h-4 w-4" />`)

### Component Structure

```
ui/src/components/terminal/
├── terminal-button.tsx        # Header button with tooltip
├── terminal-panel.tsx         # Main terminal panel (xterm.js)
├── terminal-provider.tsx      # Context for terminal state
└── use-terminal.ts            # Hook for WebSocket connection
```

### Terminal Button (`terminal-button.tsx`)

A `ghost` variant button matching the existing header style:

```tsx
<Tooltip>
  <TooltipTrigger asChild>
    <Button
      variant="ghost"
      size="icon-sm"
      onClick={toggleTerminal}
      aria-label="Toggle terminal"
    >
      <Terminal className="h-4 w-4" />
    </Button>
  </TooltipTrigger>
  <TooltipContent>Terminal</TooltipContent>
</Tooltip>
```

### Terminal Panel (`terminal-panel.tsx`)

A slide-up panel at the bottom of the viewport (similar to VS Code's integrated terminal):

```
┌──────────────────────────────────────────────────────────────────────┐
│  Header: [Ingestion] [Query] [Catalog] ...          [>_] [User]     │
├──────────────────────────────────────────────────────────────────────┤
│                                                                      │
│                         Active Tab Content                           │
│                         (Query, Catalog, etc.)                       │
│                                                                      │
├─ drag handle ────────────────────────────────────────────────────────┤
│  Terminal  ──────────────────────────────────────── [−] [□] [×]     │
│  $ claude                                                            │
│  > What would you like to do?                                        │
│  █                                                                   │
│                                                                      │
└──────────────────────────────────────────────────────────────────────┘
```

**Panel Features**:
- **Resizable**: Drag handle to resize vertically (min 150px, max 70% viewport)
- **Minimize**: Collapse to a thin bar at the bottom
- **Maximize**: Expand to fill the content area
- **Close**: Disconnect and hide panel
- **Persistent**: Panel state (open/closed, height) saved to localStorage

### xterm.js Integration

**Dependencies to add**:
```json
{
  "@xterm/xterm": "^5.5.0",
  "@xterm/addon-fit": "^0.10.0",
  "@xterm/addon-web-links": "^0.11.0",
  "@xterm/addon-webgl": "^0.18.0"
}
```

**Configuration**:
```typescript
const terminal = new Terminal({
  fontFamily: '"Geist Mono", "JetBrains Mono", monospace',
  fontSize: 14,
  cursorBlink: true,
  cursorStyle: 'block',
  scrollback: 5000,
  theme: getTerminalTheme(currentTheme), // Match Catalyst theme
});
```

**Theme Mapping**:

| Catalyst Theme | Terminal Theme |
|---------------|---------------|
| Light | Light background (#ffffff), dark text (#1e1e1e) |
| Dark | Dark background (#1e1e1e), light text (#d4d4d4) |
| Tokyo Night | Tokyo Night palette (#1a1b26 bg, #a9b1d6 fg, #7aa2f7 cursor) |

### WebSocket Connection (`use-terminal.ts`)

```typescript
function useTerminal(containerRef: RefObject<HTMLDivElement>) {
  // 1. Initialize xterm.js Terminal
  // 2. Open WebSocket to /api/terminal/ws with JWT token
  // 3. Handle ttyd protocol (command byte prefix)
  // 4. Relay terminal input → WebSocket
  // 5. Relay WebSocket messages → terminal output
  // 6. Handle resize events → send window size to ttyd
  // 7. Reconnect on disconnect with exponential backoff
  // 8. Cleanup on unmount
}
```

**Reconnection strategy**:
- On WebSocket close, show "Disconnected. Reconnecting..." in the terminal
- Exponential backoff: 1s, 2s, 4s, 8s, max 30s
- After 5 failures, show "Connection failed. Click to retry."

### Keyboard Shortcuts

| Shortcut | Action |
|----------|--------|
| `` Ctrl+` `` | Toggle terminal panel |
| `Ctrl+Shift+T` | Focus terminal |
| `Escape` (when terminal focused) | Return focus to main content |

---

## Security Considerations

### Container Isolation
- The container runs as non-root user `catalyst` (uid 1000)
- No privileged mode, no capability escalation
- Read-write access limited to `/home/catalyst/terminal` (mounted volume)
- No Docker socket mounted — cannot control other containers
- Network access limited to `catalyst-network` services

### Authentication
- WebSocket connection requires valid JWT token
- Token validated on connection establishment and periodically refreshed
- Terminal module gated behind GBAC permission (`terminal` module)
- Session tied to authenticated user

### API Key Management
- `ANTHROPIC_API_KEY` stored in `.env` (never committed to git)
- Claude CLI reads the key from environment — not visible in terminal history
- API proxy does not log terminal I/O content

### Resource Limits
Add to docker-compose service:
```yaml
deploy:
  resources:
    limits:
      memory: 1G
      cpus: '1.0'
    reservations:
      memory: 256M
      cpus: '0.25'
```

### Risks and Mitigations

| Risk | Mitigation |
|------|------------|
| Container escape | Non-root user, no Docker socket, no privileged mode |
| Network abuse | Container only reaches catalyst-network services |
| Resource exhaustion | Memory and CPU limits enforced |
| Credential exposure | API key in env vars only, not persisted in terminal history |
| Unauthorized access | JWT auth + GBAC terminal permission required |

---

## Implementation Phases

### Phase 1: Container + Basic Terminal (MVP)

**Goal**: Terminal button in UI opens a working shell in the Docker container.

1. Create `docker/terminal/Dockerfile`
2. Add `terminal` service to `docker-compose.yml`
3. Create `terminal/` directory with `CLAUDE.md`
4. Add WebSocket proxy endpoint to Python API (`api/routes/terminal.py`)
5. Build UI components: button, panel, xterm.js integration
6. Add `terminal` to GBAC permission module list
7. Wire terminal button into page header

**Deliverables**: User clicks terminal icon → panel slides up → working bash shell

### Phase 2: Claude CLI Integration

**Goal**: Claude CLI works inside the terminal with full Catalyst API knowledge.

1. Verify Claude CLI installation and `ANTHROPIC_API_KEY` configuration
2. Refine `terminal/CLAUDE.md` with comprehensive API documentation
3. Create helper scripts in `terminal/scripts/`
4. Add shell aliases/functions for common operations (e.g., `cquery "SELECT ..."`)
5. Test Claude CLI interacting with all major API endpoints

**Deliverables**: User types `claude` → Claude starts with Catalyst context → can execute API operations

### Phase 3: Polish and Multi-Session

**Goal**: Production-quality terminal experience.

1. Theme synchronization (Catalyst theme → terminal colors)
2. Multiple terminal tabs within the panel
3. Session persistence across page reloads (reconnect to existing ttyd session)
4. Terminal session audit logging
5. Read-only mode for `reader` permission level
6. Copy/paste improvements, selection handling
7. Terminal status indicator in button (connected/disconnected dot)

---

## Dependencies

### New npm packages (UI)

| Package | Version | Size | Purpose |
|---------|---------|------|---------|
| `@xterm/xterm` | ^5.5.0 | ~400KB | Terminal emulator |
| `@xterm/addon-fit` | ^0.10.0 | ~5KB | Auto-resize terminal |
| `@xterm/addon-web-links` | ^0.11.0 | ~10KB | Clickable URLs |
| `@xterm/addon-webgl` | ^0.18.0 | ~50KB | GPU-accelerated rendering |

### New Python packages (API)

| Package | Purpose |
|---------|---------|
| `websockets` | Async WebSocket client for proxy (if not already using httpx) |

### Docker image size estimate

| Layer | Size |
|-------|------|
| Debian bookworm-slim | ~80MB |
| System packages | ~50MB |
| Node.js 22 | ~60MB |
| Claude CLI | ~30MB |
| ttyd binary | ~3MB |
| **Total** | **~225MB** |

---

## Configuration

### Environment Variables

Added to `.env`:

```bash
# Terminal Module
ANTHROPIC_API_KEY=sk-ant-...           # Required for Claude CLI
TERMINAL_ENABLED=true                   # Feature toggle
TERMINAL_IDLE_TIMEOUT=3600              # Seconds before idle disconnect (default: 1 hour)
TERMINAL_MAX_SESSIONS=5                 # Max concurrent terminal sessions
```

### Feature Flag

Register `terminal_enabled` in the feature flags system:

```json
{
  "name": "terminal_enabled",
  "enabled": false,
  "description": "Enable browser-based terminal with Claude CLI"
}
```

The terminal button in the UI only renders when this flag is enabled.

---

## Future Considerations (Out of Scope for This Spec)

These items support the larger "agents in Catalyst" vision:

- **Agent mode**: Headless terminal sessions where Claude executes multi-step workflows autonomously
- **Agent templates**: Pre-built CLAUDE.md configurations for specific tasks (data quality checks, schema migration, report generation)
- **Agent scheduling**: Trigger agent sessions via the Scheduler module
- **Shared sessions**: Multiple users observing the same terminal session
- **Session recording**: Record and replay terminal sessions for auditing
- **MCP integration**: Claude CLI using Model Context Protocol servers to access Catalyst APIs natively rather than via curl
- **Custom tool containers**: User-defined Docker images with additional tools (dbt, Spark, etc.)
