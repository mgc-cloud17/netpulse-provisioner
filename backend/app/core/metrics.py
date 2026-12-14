"""Prometheus metrics registry and instrumentation helpers for NetPulse-Provisioner."""

from __future__ import annotations

from prometheus_client import CONTENT_TYPE_LATEST, CollectorRegistry, Counter, Gauge, Histogram
from prometheus_client.exposition import generate_latest

METRICS_REGISTRY = CollectorRegistry()

REQUESTS_TOTAL = Counter(
    "netpulse_requests_total",
    "Total provisioning and decommissioning requests by final outcome",
    ["environment", "subnet_size", "role", "final_status"],
    registry=METRICS_REGISTRY,
)

PROVISIONING_DURATION_SECONDS = Histogram(
    "netpulse_provisioning_duration_seconds",
    "Duration of provisioning and decommissioning IaC operations in seconds",
    ["operation", "outcome"],
    buckets=(0.1, 0.5, 1.0, 2.5, 5.0, 10.0, 30.0, 60.0, 120.0),
    registry=METRICS_REGISTRY,
)

ACTIVE_ALLOCATIONS = Gauge(
    "netpulse_active_allocations",
    "Current number of active VLAN/subnet allocations",
    registry=METRICS_REGISTRY,
)

IAC_FAILURES_TOTAL = Counter(
    "netpulse_iac_failures_total",
    "Total IaC and NetBox failures partitioned by stage",
    ["stage"],
    registry=METRICS_REGISTRY,
)


def record_request_outcome(
    environment: str,
    subnet_size: int,
    role: str,
    final_status: str,
) -> None:
    """Increment netpulse_requests_total with normalized outcome labels."""
    REQUESTS_TOTAL.labels(
        environment=environment,
        subnet_size=str(subnet_size),
        role=role,
        final_status=final_status,
    ).inc()


def observe_operation_duration(operation: str, outcome: str, duration_seconds: float) -> None:
    """Record provisioning or decommissioning IaC duration in seconds."""
    PROVISIONING_DURATION_SECONDS.labels(
        operation=operation,
        outcome=outcome,
    ).observe(max(duration_seconds, 0.0))


def record_iac_failure(stage: str) -> None:
    """Increment failure counter for stage ('netbox', 'ansible', or 'rollback')."""
    IAC_FAILURES_TOTAL.labels(stage=stage).inc()


def set_active_allocations(count: int) -> None:
    """Set gauge to the current count of ACTIVE network allocations."""
    ACTIVE_ALLOCATIONS.set(max(count, 0))


def render_metrics() -> tuple[bytes, str]:
    """Serialize Prometheus metrics payload and content-type header."""
    return generate_latest(METRICS_REGISTRY), CONTENT_TYPE_LATEST
