"""Admin-only system metrics and extended health endpoints.

Public ``GET /health`` remains in ``routes/health.py`` unchanged.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from .. import __version__
from ..observability import db_health, metrics, snapshot, uptime_seconds
from .health import _provider_status
from .scoping import request_db, require_admin

router = APIRouter(tags=["observability"])


@router.get("/api/metrics/system")
async def system_metrics(db: Session = Depends(request_db)) -> dict[str, Any]:
    """Org-scoped aggregate counts and process-local request metrics (admin only)."""
    require_admin(db, "Only administrators can view system metrics")
    return snapshot(db, db.info["actor"].org_id)


@router.get("/api/health/details")
async def health_details(db: Session = Depends(request_db)) -> dict[str, Any]:
    """Extended health check with DB latency, provider config, and request totals (admin only)."""
    require_admin(db, "Only administrators can view health details")
    db_info = db_health(db)
    return {
        "status": "ok" if db_info["status"] == "connected" else "degraded",
        "version": __version__,
        "uptime_seconds": uptime_seconds(),
        "db": db_info,
        **_provider_status(),
        "requests": metrics.summary(),
    }
