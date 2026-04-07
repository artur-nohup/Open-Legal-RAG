# syntax=docker/dockerfile:1.7
FROM python:3.11-slim

WORKDIR /app
COPY requirements.txt .
RUN --mount=type=cache,target=/root/.cache/pip pip install -r requirements.txt

# Copy shared modules
COPY --from=shared sentry_config.py ./sentry_config.py
COPY --from=shared resource_metrics.py ./resource_metrics.py
COPY --from=shared llm_span.py ./llm_span.py

# Copy application code
COPY . /app/agentic_chunker/

ENV DATA_DIR=/data
ENV PYTHONPATH=/app

EXPOSE 8000

CMD ["uvicorn", "agentic_chunker.api.app:app", "--host", "0.0.0.0", "--port", "8000"]
