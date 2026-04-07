"""Sentry setup and small metric helpers for the sync daemon."""

from __future__ import annotations

import logging
import os
import socket
from collections.abc import Mapping

import sentry_sdk
from sentry_sdk.integrations.logging import LoggingIntegration

logger = logging.getLogger(__name__)


def _parse_log_level(value: str, default: int) -> int:
    level = getattr(logging, value.upper(), None)
    return level if isinstance(level, int) else default


def _parse_sample_rate(value: str, default: float) -> float:
    try:
        sample_rate = float(value)
    except (TypeError, ValueError):
        return default
    return max(0.0, min(1.0, sample_rate))


def _before_send(event, hint):
    """Drop shutdown noise that does not need alerting."""
    exc_info = hint.get("exc_info")
    if exc_info:
        exc_type = exc_info[0]
        if exc_type.__name__ in {"CancelledError", "GeneratorExit", "KeyboardInterrupt", "SystemExit"}:
            return None
    return event


def _before_send_transaction(event, hint):
    """Keep tracing focused on meaningful work."""
    if event.get("transaction") == "sync.sleep":
        return None
    return event


def init_sentry(service_name: str = "sync-daemon") -> bool:
    """Initialise Sentry for the VM-hosted sync daemon."""
    dsn = os.environ.get("SENTRY_DSN", "").strip()
    if not dsn:
        logger.info("Sentry disabled for %s (SENTRY_DSN not set)", service_name)
        return False

    host_name = socket.gethostname()
    breadcrumb_level = _parse_log_level(
        os.environ.get("SENTRY_BREADCRUMB_LEVEL", "INFO"),
        logging.INFO,
    )
    event_level = _parse_log_level(
        os.environ.get("SENTRY_EVENT_LEVEL", "ERROR"),
        logging.ERROR,
    )

    sentry_sdk.init(
        dsn=dsn,
        environment=os.environ.get("SENTRY_ENVIRONMENT", "dev"),
        release=os.environ.get("SENTRY_RELEASE", "unknown"),
        traces_sample_rate=_parse_sample_rate(
            os.environ.get("SENTRY_TRACES_SAMPLE_RATE", "1.0"),
            1.0,
        ),
        enable_logs=True,
        send_default_pii=False,
        server_name=host_name,
        before_send=_before_send,
        before_send_transaction=_before_send_transaction,
        integrations=[
            LoggingIntegration(
                level=breadcrumb_level,
                event_level=event_level,
            ),
        ],
    )

    global_scope = sentry_sdk.get_global_scope()
    global_scope.set_attribute("service.name", service_name)
    global_scope.set_attribute("host.name", host_name)
    global_scope.set_attribute(
        "machine.role",
        os.environ.get("SENTRY_MACHINE_ROLE", "vpn-gateway-sync"),
    )

    sentry_sdk.set_tag("service", service_name)
    sentry_sdk.set_tag("service.name", service_name)
    sentry_sdk.set_tag("host.name", host_name)
    sentry_sdk.set_tag("machine.role", os.environ.get("SENTRY_MACHINE_ROLE", "vpn-gateway-sync"))

    logger.info(
        "Sentry initialized for %s (environment=%s)",
        service_name,
        os.environ.get("SENTRY_ENVIRONMENT", "dev"),
    )
    return True


def _metric_attributes(attributes: Mapping[str, object] | None = None, **extra: object) -> dict[str, str]:
    merged: dict[str, object] = {}
    if attributes:
        merged.update(attributes)
    merged.update(extra)
    return {
        key: str(value)
        for key, value in merged.items()
        if value is not None and value != ""
    }


def count_metric(
    name: str,
    value: int,
    *,
    attributes: Mapping[str, object] | None = None,
    **extra: object,
) -> None:
    if value <= 0:
        return
    sentry_sdk.metrics.count(
        name,
        value,
        attributes=_metric_attributes(attributes, **extra),
    )


def gauge_metric(
    name: str,
    value: int | float,
    *,
    unit: str = "none",
    attributes: Mapping[str, object] | None = None,
    **extra: object,
) -> None:
    sentry_sdk.metrics.gauge(
        name,
        value,
        unit=unit,
        attributes=_metric_attributes(attributes, **extra),
    )
