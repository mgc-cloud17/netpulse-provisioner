"""Health and Prometheus metrics endpoints (GET /api/v1/health, GET /metrics)."""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy import func, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.metrics import render_metrics, set_active_allocations
from app.db.session import get_db
from app.models.network_allocation import NetworkAllocation
from app.schemas.audit import HealthResponse
from app.services.netbox_client import NetBoxClient

logger = logging.getLogger("netpulse.health")
router = APIRouter(tags=["Observability"])


@router.get(
    "/api/v1/health",
    response_model=HealthResponse,
    responses={503: {"model": HealthResponse}},
)
async def healthcheck(
    response: Response,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> HealthResponse:
    """Verify connectivity to PostgreSQL (app-db) and NetBox REST API."""
    db_status = "ok"
    try:
        await db.execute(text("SELECT 1"))
    except SQLAlchemyError:
        logger.warning("healthcheck_app_db_unavailable")
        db_status = "unavailable"

    netbox_ok = await NetBoxClient().check_health()
    netbox_status = "ok" if netbox_ok else "unavailable"
    if not netbox_ok:
        logger.warning("healthcheck_netbox_unavailable")

    overall_ok = db_status == "ok" and netbox_status == "ok"
    if not overall_ok:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE

    return HealthResponse(
        status="ok" if overall_ok else "degraded",
        app_db=db_status,
        netbox=netbox_status,
        timestamp_utc=datetime.now(UTC),
    )


@router.get("/metrics", include_in_schema=True)
async def prometheus_metrics(
    db: Annotated[AsyncSession, Depends(get_db)],
) -> Response:
    """Expose Prometheus metrics for scraping."""
    try:
        active_count = int(
            (
                await db.scalar(
                    select(func.count(NetworkAllocation.id)).where(
                        NetworkAllocation.allocation_status == "ACTIVE"
                    )
                )
            )
            or 0
        )
        set_active_allocations(active_count)
    except SQLAlchemyError:
        logger.warning("metrics_active_allocations_refresh_failed")

    payload, content_type = render_metrics()
    return Response(content=payload, media_type=content_type)
