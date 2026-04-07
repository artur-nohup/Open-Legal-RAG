# syntax=docker/dockerfile:1.7
FROM python:3.11-slim

WORKDIR /app

# Install ODBC Driver 18 for SQL Server
# NOTE: Do NOT use apt-get autoremove after purging build deps — it can
#       remove runtime libraries (libodbc2, libltdl7) needed by the driver.
RUN apt-get update && \
    apt-get install -y --no-install-recommends curl gnupg2 apt-transport-https && \
    curl -fsSL https://packages.microsoft.com/keys/microsoft.asc | gpg --dearmor -o /usr/share/keyrings/microsoft-prod.gpg && \
    echo "deb [signed-by=/usr/share/keyrings/microsoft-prod.gpg] https://packages.microsoft.com/debian/12/prod bookworm main" > /etc/apt/sources.list.d/mssql-release.list && \
    apt-get update && \
    ACCEPT_EULA=Y apt-get install -y --no-install-recommends msodbcsql18 unixodbc-dev && \
    apt-get purge -y curl gnupg2 apt-transport-https && \
    rm -rf /var/lib/apt/lists/* && \
    ls /opt/microsoft/msodbcsql18/lib64/libmsodbcsql-*.so.* && \
    odbcinst -q -d

COPY requirements.txt .
RUN --mount=type=cache,target=/root/.cache/pip pip install -r requirements.txt

# Copy shared modules
COPY --from=shared health_probe.py ./health_probe.py
COPY --from=shared sentry_config.py ./sentry_config.py
COPY --from=shared pipeline_common.py ./pipeline_common.py
COPY --from=shared pipeline_worker.py ./pipeline_worker.py
COPY --from=shared queue_worker.py ./queue_worker.py
COPY --from=shared resource_metrics.py ./resource_metrics.py
COPY --from=shared rate_limiter.py ./rate_limiter.py
COPY --from=shared llm_span.py ./llm_span.py

# Copy agentic chunker packages
COPY --from=agentic_chunker __init__.py /app/agentic_chunker/__init__.py
COPY --from=agentic_chunker core/ /app/agentic_chunker/core/
COPY --from=agentic_chunker llm/ /app/agentic_chunker/llm/
COPY --from=agentic_chunker storage/ /app/agentic_chunker/storage/

# Copy chunking worker code
COPY . /app/chunking_worker/

ENV PYTHONPATH=/app

CMD ["python", "-m", "chunking_worker.main"]
