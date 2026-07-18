# Workspaces app image — BUILD CONTEXT IS THE REPO ROOT (monorepo workspaces):
#   docker build -f apps/workspaces/Dockerfile .
FROM node:22-alpine AS deps
WORKDIR /repo
COPY package.json package-lock.json ./
COPY apps/workspaces/package.json apps/workspaces/
COPY packages/tokens/package.json packages/tokens/
COPY packages/ui/package.json packages/ui/
COPY ui/package.json ui/
RUN npm ci

FROM node:22-alpine AS builder
WORKDIR /repo
COPY --from=deps /repo/node_modules ./node_modules
COPY . .
RUN npm run build --workspace workspaces-app

FROM node:22-alpine AS runner
WORKDIR /app
RUN addgroup --system --gid 1001 nodejs && adduser --system --uid 1001 nextjs

COPY --from=builder /repo/apps/workspaces/.next/standalone ./
COPY --from=builder /repo/apps/workspaces/.next/static ./apps/workspaces/.next/static
COPY --from=builder /repo/apps/workspaces/public ./apps/workspaces/public

ARG GIT_SHA=unknown
ENV GIT_SHA=$GIT_SHA

USER nextjs
EXPOSE 3000
ENV PORT=3000
ENV HOSTNAME=0.0.0.0
CMD ["node", "apps/workspaces/server.js"]
