# catalyst-mcp / foundry-mcp: build context is mcp/ (docker build -t … ./mcp).
# BINARY picks the command under cmd/ and its runtime stage; the default,
# catalyst-mcp, builds exactly the image it always has:
#   docker build --build-arg GIT_SHA=... -t localhost:30500/catalyst/mcp:latest ./mcp
#   docker build --build-arg BINARY=foundry-mcp --build-arg GIT_SHA=... \
#     -t localhost:30500/catalyst/foundry-mcp:latest ./mcp
# An exec-form ENTRYPOINT cannot expand an ARG (and distroless has no shell),
# so each binary has its own runtime stage and the last FROM selects one.
ARG BINARY=catalyst-mcp

FROM golang:1.26.12-alpine AS build
WORKDIR /src
COPY go.mod go.sum ./
RUN go mod download
COPY . .
ARG GIT_SHA=dev
ARG BINARY
RUN CGO_ENABLED=0 GOOS=linux go build -trimpath \
      -ldflags "-s -w -X main.version=${GIT_SHA}" \
      -o /out/${BINARY} ./cmd/${BINARY}

FROM gcr.io/distroless/static-debian12:nonroot AS runtime-catalyst-mcp
# /out/ holds only the selected binary; copying the directory keeps the legacy
# (non-BuildKit) builder, which builds every stage, from failing on the other.
COPY --from=build /out/ /
USER nonroot:nonroot
EXPOSE 8819
ENTRYPOINT ["/catalyst-mcp"]

FROM gcr.io/distroless/static-debian12:nonroot AS runtime-foundry-mcp
COPY --from=build /out/ /
USER nonroot:nonroot
EXPOSE 8820
ENTRYPOINT ["/foundry-mcp"]

FROM runtime-${BINARY}
