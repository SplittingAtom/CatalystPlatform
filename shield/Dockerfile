FROM golang:1.24-alpine AS builder
WORKDIR /app
COPY go.mod ./
COPY . .
RUN go mod tidy && CGO_ENABLED=0 GOOS=linux go build -o shield .

FROM alpine:3.19
RUN apk add --no-cache ca-certificates
COPY --from=builder /app/shield /usr/local/bin/shield
EXPOSE 8818
CMD ["shield"]
