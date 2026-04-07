# syntax=docker/dockerfile:1.7
FROM python:3.11-slim

WORKDIR /app

# Install git (needed for reading bare repos)
RUN apt-get update && \
    apt-get install -y --no-install-recommends git && \
    rm -rf /var/lib/apt/lists/* && \
    git config --global init.defaultBranch main

COPY requirements.txt .
RUN --mount=type=cache,target=/root/.cache/pip pip install -r requirements.txt

COPY --from=shared sentry_config.py ./sentry_config.py
COPY --from=shared resource_metrics.py ./resource_metrics.py

COPY . .

EXPOSE 8000
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
