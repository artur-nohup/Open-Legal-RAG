# syntax=docker/dockerfile:1.7
# Stage 1: Build search binary
FROM golang:1.23-alpine AS search-builder
WORKDIR /build
COPY --from=search . .
RUN CGO_ENABLED=0 go build -mod=vendor -ldflags="-s -w" -o search .

# Stage 2: Worker image
FROM python:3.11-slim

WORKDIR /app

# Install git (required for repo operations)
RUN apt-get update && \
    apt-get install -y --no-install-recommends git && \
    rm -rf /var/lib/apt/lists/*

# Copy search binary from builder
COPY --from=search-builder /build/search /usr/local/bin/search

COPY requirements.txt .
RUN --mount=type=cache,target=/root/.cache/pip pip install -r requirements.txt

COPY --from=shared sentry_config.py ./sentry_config.py
COPY --from=shared resource_metrics.py ./resource_metrics.py

COPY . .

CMD ["python", "main.py"]
