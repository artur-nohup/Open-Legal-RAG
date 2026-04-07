"""Shared Sentry SDK initialisation for all Python services."""

import logging
import os

import sentry_sdk

logger = logging.getLogger(__name__)

try:
    from sentry_sdk.integrations.openai import OpenAIIntegration
except Exception:
    OpenAIIntegration = None

# Log messages at these levels are forwarded to Sentry as events.
# DEBUG and INFO stay local to avoid spamming Sentry with routine output.
_SENTRY_LOG_LEVEL = logging.WARNING


def _before_send(event, hint):
    """Drop noisy events that add cost without value."""
    exc_info = hint.get("exc_info")
    if exc_info:
        exc_type = exc_info[0]
        # Don't send routine connection-closed / cancelled errors — they're
        # expected during graceful shutdown and KEDA scale-down.
        ignored = (
            "CancelledError",
            "GeneratorExit",
            "KeyboardInterrupt",
            "SystemExit",
        )
        if exc_type.__name__ in ignored:
            return None
    return event


def _before_send_transaction(event, hint):
    """Drop low-value transactions to control cost."""
    transaction_name = event.get("transaction", "")
    # Health-check endpoints fire every 10-30s — not worth tracing.
    if transaction_name in ("/health", "/healthz", "GET /health"):
        return None
    return event


def init_sentry(service_name: str) -> None:
    """Initialise Sentry error tracking and structured logging.

    Does nothing when SENTRY_DSN is empty — safe for local development.
    Sets global tags for container/replica identification so every event,
    transaction, and metric can be filtered by instance.
    """
    dsn = os.environ.get("SENTRY_DSN", "")
    if not dsn:
        return

    include_prompts = os.environ.get("SENTRY_INCLUDE_PROMPTS", "false").lower() == "true"

    sentry_sdk.init(
        dsn=dsn,
        environment=os.environ.get("SENTRY_ENVIRONMENT", "dev"),
        release=os.environ.get("SENTRY_RELEASE", "unknown"),
        traces_sample_rate=float(os.environ.get("SENTRY_TRACES_SAMPLE_RATE", "1.0")),
        enable_logs=True,
        send_default_pii=include_prompts,
        server_name=service_name,
        before_send=_before_send,
        before_send_transaction=_before_send_transaction,
        integrations=[
            i for i in [
                OpenAIIntegration(include_prompts=include_prompts) if OpenAIIntegration else None,
            ] if i is not None
        ],
    )

    # Suppress noisy Azure SDK HTTP trace logging that floods Sentry logs
    logging.getLogger("azure.core.pipeline.policies.http_logging_policy").setLevel(logging.WARNING)
    logging.getLogger("azure.core.pipeline.policies").setLevel(logging.WARNING)
    logging.getLogger("azure.identity").setLevel(logging.WARNING)

    # Scope attributes — flow to structured logs, metrics, and spans.
    # Tags do NOT propagate to log items; only scope attributes do.
    global_scope = sentry_sdk.get_global_scope()
    global_scope.set_attribute("service.name", service_name)
    global_scope.set_attribute("container.name", os.environ.get("CONTAINER_APP_NAME", "unknown"))
    global_scope.set_attribute("container.replica", os.environ.get("CONTAINER_APP_REPLICA_NAME", "unknown"))

    # Tags — applied to error events and transactions (not logs).
    # Keep for backward-compatible filtering in Issues and Performance views.
    sentry_sdk.set_tag("service", service_name)
    sentry_sdk.set_tag("service.name", service_name)
    sentry_sdk.set_tag("container.name", os.environ.get("CONTAINER_APP_NAME", "unknown"))
    sentry_sdk.set_tag("container.replica", os.environ.get("CONTAINER_APP_REPLICA_NAME", "unknown"))
    sentry_sdk.set_tag("container.revision", os.environ.get("CONTAINER_APP_REVISION", "unknown"))
