#!/usr/bin/env python3
"""Sentry Dashboard Sync — define dashboards in YAML, sync to Sentry API.

Usage:
    python sentry/sync.py [--dry-run] [--dashboard <name>]

Environment variables:
    SENTRY_AUTH_TOKEN   — Sentry auth token with org:read + org:write scopes
    SENTRY_ORG          — Sentry organization slug (default: REDACTED)
    SENTRY_REGION       — Sentry region: "us" or "de" (default: "de", Sentry EU)

The script reads all YAML files from sentry/dashboards/, compares them with
the dashboards that exist in Sentry (matched by title), and creates or updates
as needed.  Widget layouts are preserved from the YAML definitions.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import yaml

logging.basicConfig(level=logging.INFO, format="%(levelname)s  %(message)s")
log = logging.getLogger("sentry-sync")

DASHBOARDS_DIR = Path(__file__).resolve().parent / "dashboards"

# ── Sentry API helpers ──────────────────────────────────────────────────────

BASE_URLS = {
    "us": "https://sentry.io/api/0",
    "de": "https://de.sentry.io/api/0",
}


def _api_base() -> str:
    region = os.environ.get("SENTRY_REGION", "de").lower()
    return BASE_URLS.get(region, BASE_URLS["de"])


def _auth_token() -> str:
    token = os.environ.get("SENTRY_AUTH_TOKEN", "")
    if not token:
        log.error("SENTRY_AUTH_TOKEN is not set")
        sys.exit(1)
    return token


def _org() -> str:
    return os.environ.get("SENTRY_ORG", "REDACTED")


def _request(method: str, path: str, body: dict | None = None) -> Any:
    """Make an authenticated request to the Sentry API."""
    url = f"{_api_base()}/organizations/{_org()}/{path}"
    headers = {
        "Authorization": f"Bearer {_auth_token()}",
        "Content-Type": "application/json",
    }
    data = json.dumps(body).encode() if body else None
    req = Request(url, data=data, headers=headers, method=method)

    for attempt in range(3):
        try:
            with urlopen(req, timeout=30) as resp:
                raw = resp.read()
                return json.loads(raw) if raw else None
        except HTTPError as e:
            if e.code == 429:
                retry_after = int(e.headers.get("Retry-After", "5"))
                log.warning("Rate-limited, retrying in %ds…", retry_after)
                time.sleep(retry_after)
                continue
            body_text = e.read().decode("utf-8", errors="replace")
            log.error("HTTP %d %s — %s\n%s", e.code, method, url, body_text)
            raise
    raise RuntimeError("Exceeded retry limit")


# ── Dashboard YAML loading ──────────────────────────────────────────────────

def load_dashboard_files(filter_name: str | None = None) -> list[dict]:
    """Load and validate YAML dashboard definitions."""
    files = sorted(DASHBOARDS_DIR.glob("*.yaml")) + sorted(DASHBOARDS_DIR.glob("*.yml"))
    if not files:
        log.warning("No dashboard files found in %s", DASHBOARDS_DIR)
        return []

    dashboards = []
    for f in files:
        if filter_name and f.stem != filter_name:
            continue
        with open(f) as fh:
            doc = yaml.safe_load(fh)
        if not doc or "title" not in doc:
            log.warning("Skipping %s — missing 'title'", f.name)
            continue
        doc["_source_file"] = f.name
        dashboards.append(doc)
    return dashboards


# ── YAML → Sentry API payload conversion ────────────────────────────────────

# Grid: 6 columns, each widget unit = 1 col / 1 row
# Default sizes by display type
DEFAULT_LAYOUTS = {
    "big_number": {"x": 0, "y": 0, "w": 1, "h": 1, "minH": 1},
    "line":       {"x": 0, "y": 0, "w": 4, "h": 2, "minH": 2},
    "area":       {"x": 0, "y": 0, "w": 4, "h": 2, "minH": 2},
    "bar":        {"x": 0, "y": 0, "w": 4, "h": 2, "minH": 2},
    "table":      {"x": 0, "y": 0, "w": 6, "h": 2, "minH": 2},
}


def _build_query(q: dict) -> dict:
    """Convert a YAML query block to the Sentry widget query format."""
    result: dict[str, Any] = {
        "name": q.get("name", ""),
        "conditions": q.get("conditions", ""),
        "orderby": q.get("orderby", ""),
    }

    # fields is the legacy catch-all; aggregates + columns is the modern split
    fields = q.get("fields", [])
    aggregates = q.get("aggregates", [])
    columns = q.get("columns", [])

    if aggregates or columns:
        result["fields"] = aggregates + columns
        result["aggregates"] = aggregates
        result["columns"] = columns
    elif fields:
        result["fields"] = fields
        result["aggregates"] = fields  # for chart widgets, fields = aggregates
        result["columns"] = []
    else:
        result["fields"] = ["count()"]
        result["aggregates"] = ["count()"]
        result["columns"] = []

    if "field_aliases" in q:
        result["field_aliases"] = q["field_aliases"]

    if "is_hidden" in q:
        result["is_hidden"] = q["is_hidden"]

    return result


def _auto_layout(widgets: list[dict]) -> list[dict]:
    """Assign grid positions if not explicitly set in the YAML."""
    x, y = 0, 0
    row_height = 0
    for w in widgets:
        if "layout" in w and w["layout"]:
            continue
        display = w.get("display_type", "line")
        default = DEFAULT_LAYOUTS.get(display, DEFAULT_LAYOUTS["line"]).copy()
        if x + default["w"] > 6:
            x = 0
            y += row_height
            row_height = 0
        default["x"] = x
        default["y"] = y
        w["layout"] = default
        x += default["w"]
        row_height = max(row_height, default["h"])
    return widgets


def yaml_to_payload(doc: dict) -> dict:
    """Convert a YAML dashboard definition to a Sentry API payload."""
    widgets = []
    for w in doc.get("widgets", []):
        widget: dict[str, Any] = {
            "title": w["title"],
            "display_type": w.get("display_type", "line"),
            "queries": [_build_query(q) for q in w.get("queries", [{"fields": ["count()"]}])],
        }
        if "widget_type" in w:
            widget["widget_type"] = w["widget_type"]
        if "interval" in w:
            widget["interval"] = w["interval"]
        if "limit" in w:
            widget["limit"] = w["limit"]
        if "layout" in w:
            widget["layout"] = w["layout"]
        if "description" in w:
            widget["description"] = w["description"]
        if "thresholds" in w:
            widget["thresholds"] = w["thresholds"]
        widgets.append(widget)

    widgets = _auto_layout(widgets)

    payload: dict[str, Any] = {
        "title": doc["title"],
        "widgets": widgets,
    }

    if "environment" in doc:
        payload["environment"] = doc["environment"]
    if "period" in doc:
        payload["period"] = doc["period"]
    if "filters" in doc:
        payload["filters"] = doc["filters"]

    return payload


# ── Sync logic ──────────────────────────────────────────────────────────────

def list_remote_dashboards() -> dict[str, dict]:
    """Fetch all dashboards from Sentry, keyed by title."""
    items = _request("GET", "dashboards/?per_page=100")
    return {d["title"]: d for d in items}


def get_remote_dashboard(dashboard_id: str) -> dict:
    """Fetch a single dashboard with full widget details."""
    return _request("GET", f"dashboards/{dashboard_id}/")


def create_dashboard(payload: dict) -> dict:
    """Create a new dashboard in Sentry."""
    return _request("POST", "dashboards/", payload)


def update_dashboard(dashboard_id: str, payload: dict) -> dict:
    """Replace a dashboard in Sentry (PUT = full replace)."""
    return _request("PUT", f"dashboards/{dashboard_id}/", payload)


def sync_dashboards(dashboards: list[dict], dry_run: bool = False) -> None:
    """Sync local dashboard definitions to Sentry."""
    remote = list_remote_dashboards()
    log.info("Found %d remote dashboards, %d local definitions",
             len(remote), len(dashboards))

    for doc in dashboards:
        title = doc["title"]
        source = doc.get("_source_file", "?")
        payload = yaml_to_payload(doc)

        if title in remote:
            dashboard_id = remote[title]["id"]
            if dry_run:
                log.info("[DRY-RUN] Would update '%s' (id=%s) from %s",
                         title, dashboard_id, source)
            else:
                update_dashboard(dashboard_id, payload)
                log.info("Updated '%s' (id=%s) from %s", title, dashboard_id, source)
        else:
            if dry_run:
                log.info("[DRY-RUN] Would create '%s' from %s", title, source)
            else:
                result = create_dashboard(payload)
                log.info("Created '%s' (id=%s) from %s",
                         title, result.get("id", "?"), source)


# ── CLI ─────────────────────────────────────────────────────────────────────

def main() -> None:
    parser = argparse.ArgumentParser(description="Sync Sentry dashboards from YAML definitions")
    parser.add_argument("--dry-run", action="store_true",
                        help="Show what would happen without making changes")
    parser.add_argument("--dashboard", type=str, default=None,
                        help="Sync only the dashboard with this filename stem (e.g. 'pipeline-health')")
    parser.add_argument("--dump", type=str, default=None,
                        help="Dump a remote dashboard by ID to stdout as YAML (for bootstrapping)")
    args = parser.parse_args()

    if args.dump:
        remote = get_remote_dashboard(args.dump)
        # Strip server-generated fields for a clean YAML
        for key in ("id", "dateCreated", "createdBy", "isFavorited", "prebuiltId",
                     "permissions", "expired", "utc", "start", "end"):
            remote.pop(key, None)
        for w in remote.get("widgets", []):
            for key in ("id", "dateCreated", "dashboardId", "datasetSource",
                         "exploreUrls", "changedReason"):
                w.pop(key, None)
            for q in w.get("queries", []):
                for key in ("id", "widgetId", "onDemand", "isHidden",
                             "selectedAggregate", "linkedDashboards"):
                    q.pop(key, None)
        print(yaml.dump(remote, default_flow_style=False, sort_keys=False))
        return

    dashboards = load_dashboard_files(filter_name=args.dashboard)
    if not dashboards:
        log.error("No dashboard definitions to sync")
        sys.exit(1)

    sync_dashboards(dashboards, dry_run=args.dry_run)


if __name__ == "__main__":
    main()
