#!/usr/bin/env python3
"""CLI tool to populate the extraction queue from SQL.

Queries document_step_state for eligible documents and sends JSON
messages to the Azure Storage Queue for processing by the extraction
worker.

Usage:
    # Extract all documents flagged for extraction that haven't been queued:
    python enqueue.py --where "should_run = 1 AND is_done = 0 AND error IS NULL AND step_id = 'extraction'" --limit 1000

    # Extract only PDFs (join with document_metadata):
    python enqueue.py --where "dss.should_run = 1 AND dss.is_done = 0 AND dss.step_id = 'extraction' AND dm.extension = '.pdf'" --join-metadata --limit 1000

    # Re-extract specific documents:
    python enqueue.py --where "row_key IN ('doc1', 'doc2', 'doc3') AND step_id = 'extraction'"

    # Extract everything in a dossier:
    python enqueue.py --where "dss.step_id = 'extraction' AND dss.should_run = 1 AND dss.is_done = 0 AND dm.dossier_id = '12345'" --join-metadata

    # Dry run (show what would be enqueued):
    python enqueue.py --where "should_run = 1 AND is_done = 0 AND step_id = 'extraction'" --limit 100 --dry-run
"""

import argparse
import base64
import json
import logging

import pyodbc

from queue_client import ExtractionQueueClient
from pipeline_common import get_odbc_connection_string

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)
logger = logging.getLogger("enqueue")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Populate the extraction queue from SQL document_step_state."
    )
    parser.add_argument(
        "--where",
        required=True,
        help=(
            'SQL WHERE clause to filter documents from document_step_state (alias dss). '
            'E.g. "should_run = 1 AND is_done = 0 AND step_id = \'extraction\'"'
        ),
    )
    parser.add_argument(
        "--join-metadata",
        action="store_true",
        help="JOIN document_metadata (alias dm) so you can filter on metadata columns like extension or dossier_id",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Maximum number of documents to enqueue",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Show what would be enqueued without actually sending messages",
    )
    args = parser.parse_args()

    # Build query
    top_clause = f"TOP {args.limit} " if args.limit else ""
    join_clause = (
        "INNER JOIN document_metadata dm ON dss.row_key = dm.row_key "
        if args.join_metadata
        else ""
    )
    query = (
        f"SELECT {top_clause}dss.row_key, dss.step_id "
        f"FROM document_step_state dss "
        f"{join_clause}"
        f"WHERE {args.where}"
    )

    logger.info("Query: %s", query)

    # Execute query
    conn_str = get_odbc_connection_string()
    with pyodbc.connect(conn_str) as conn:
        cursor = conn.cursor()
        cursor.execute(query)
        rows = [(row[0], row[1]) for row in cursor.fetchall()]

    logger.info("Found %d documents matching filter", len(rows))

    if not rows:
        logger.info("Nothing to enqueue")
        return

    if args.dry_run:
        for row_key, step_id in rows[:20]:
            logger.info("  [dry-run] Would enqueue: row_key=%s step_id=%s", row_key, step_id)
        if len(rows) > 20:
            logger.info("  ... and %d more", len(rows) - 20)
        return

    # Send JSON messages to the extraction queue
    queue = ExtractionQueueClient()
    enqueued = 0

    for row_key, step_id in rows:
        message = {
            "row_key": row_key,
            "step_id": step_id,
        }
        encoded = base64.b64encode(json.dumps(message).encode()).decode()

        try:
            queue.send_message(encoded)
            enqueued += 1
        except Exception:
            logger.exception("Failed to enqueue row_key=%s step_id=%s", row_key, step_id)

    logger.info("Enqueued %d / %d documents", enqueued, len(rows))


if __name__ == "__main__":
    main()
