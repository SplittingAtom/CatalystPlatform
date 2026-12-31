# Catalyst Flight Server - Rust
# Multi-stage build for minimal production image

# ============================================================================
# Build Stage
# ============================================================================
# Pinned stable toolchain (reproducible); the same version as rust-toolchain.toml, which CI checks. MSRV: datafusion 54.2 = 1.88, iceberg 0.11 = 1.95.
FROM rust:1.100.1-bookworm AS builder

WORKDIR /build

# Install build dependencies
RUN apt-get update && apt-get install -y \
    cmake \
    protobuf-compiler \
    libssl-dev \
    pkg-config \
    && rm -rf /var/lib/apt/lists/*

# Create a new empty project for caching dependencies
RUN USER=root cargo new --bin catalyst-flight
WORKDIR /build/catalyst-flight

# Copy Cargo files first for better layer caching
COPY Cargo.toml Cargo.lock* ./

# Build dependencies only (this layer will be cached). A dependency that does
# not build fails here, not later in the build of the real source (CAT-82).
RUN cargo build --release

# Remove dummy source AND binary to force rebuild with real source
RUN rm -rf src target/release/catalyst-flight target/release/deps/catalyst*

# Copy source code
COPY src ./src

# Touch source files to ensure cargo detects changes and rebuild
RUN touch src/main.rs && cargo build --release

# ============================================================================
# Runtime Stage
# ============================================================================
FROM debian:bookworm-slim AS runtime

# Install runtime dependencies
RUN apt-get update && apt-get install -y \
    ca-certificates \
    curl \
    libssl3 \
    && rm -rf /var/lib/apt/lists/*

# Create non-root user
RUN useradd -m -u 1000 -s /bin/bash catalyst

WORKDIR /app

# Copy the binary from builder
COPY --from=builder /build/catalyst-flight/target/release/catalyst-flight /app/catalyst-flight

# Set ownership
RUN chown -R catalyst:catalyst /app

USER catalyst

# Expose Flight (gRPC) and HTTP ports
EXPOSE 8816 8817

# Health check via HTTP endpoint
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD curl -sf http://localhost:8817/health || exit 1

# Environment variables with defaults
ENV FLIGHT_RUST_HOST=0.0.0.0
ENV FLIGHT_RUST_PORT=8816
ENV FLIGHT_HTTP_PORT=8817
ENV ICEBERG_REST_URI=http://api:8000/v1/catalyst
ENV RUST_LOG=info,catalyst_flight_rust=debug

# Run the server
CMD ["/app/catalyst-flight"]
