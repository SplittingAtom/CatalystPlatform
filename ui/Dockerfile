# UI image — BUILD CONTEXT IS THE REPO ROOT (monorepo workspaces):
#   docker build -f ui/Dockerfile .
# ui/Dockerfile.dockerignore scopes the context (BuildKit).
FROM node:22-alpine AS deps
WORKDIR /repo
COPY package.json package-lock.json ./
COPY ui/package.json ui/
COPY packages/tokens/package.json packages/tokens/
COPY packages/ui/package.json packages/ui/
RUN npm ci

FROM node:22-alpine AS builder
WORKDIR /repo
COPY --from=deps /repo/node_modules ./node_modules
COPY . .

# NEXT_PUBLIC_ vars must be set at build time
ARG NEXT_PUBLIC_API_URL
ARG NEXT_PUBLIC_RUST_API_URL
ARG NEXT_PUBLIC_SUPABASE_URL
ARG NEXT_PUBLIC_SUPABASE_ANON_KEY

RUN npm run build --workspace ui

FROM node:22-alpine AS runner
WORKDIR /app

RUN addgroup --system --gid 1001 nodejs && \
    adduser --system --uid 1001 nextjs

# Standalone output is rooted at the repo (outputFileTracingRoot): server.js
# lives under ui/ with a shared node_modules beside it.
COPY --from=builder /repo/ui/.next/standalone ./
COPY --from=builder /repo/ui/.next/static ./ui/.next/static
COPY --from=builder /repo/ui/public ./ui/public

# Build provenance for /api/build-info — GIT_SHA comes from the deploy
# script (the build context has no .git); the stamp records image build time.
ARG GIT_SHA=unknown
ENV GIT_SHA=$GIT_SHA
RUN date -u +"%Y-%m-%dT%H:%M:%SZ" > /app/.build-time

USER nextjs

EXPOSE 3000
ENV PORT=3000
ENV HOSTNAME=0.0.0.0

HEALTHCHECK --interval=10s --timeout=5s --retries=3 --start-period=10s \
    CMD wget -q --spider http://localhost:3000/ || exit 1

CMD ["node", "ui/server.js"]
