# catalyst-mcp: build context is mcp/ (docker build -t … ./mcp).
FROM golang:1.26.9-alpine AS build
WORKDIR /src
COPY go.mod go.sum ./
RUN go mod download
COPY . .
ARG GIT_SHA=dev
RUN CGO_ENABLED=0 GOOS=linux go build -trimpath \
      -ldflags "-s -w -X main.version=${GIT_SHA}" \
      -o /out/catalyst-mcp ./cmd/catalyst-mcp

FROM gcr.io/distroless/static-debian12:nonroot
COPY --from=build /out/catalyst-mcp /catalyst-mcp
USER nonroot:nonroot
EXPOSE 8819
ENTRYPOINT ["/catalyst-mcp"]
