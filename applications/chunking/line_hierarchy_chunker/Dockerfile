FROM python:3.11-slim

WORKDIR /app

COPY applications/chunking/line_hierarchy_chunker/requirements.txt .
RUN --mount=type=cache,target=/root/.cache/pip pip install -r requirements.txt

COPY applications/chunking/line_hierarchy_chunker/ /app/

ENV PYTHONPATH=/app

EXPOSE 8011

CMD ["uvicorn", "line_hierarchy_chunker.api.app:app", "--host", "0.0.0.0", "--port", "8011"]
