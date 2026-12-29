"""Request observability: structured JSON logging, in-memory metrics, and aggregate health snapshots.

Strictly excludes personal data, raw request paths containing IDs, query
strings, headers, bodies, emails, names, and entity identifiers.
"""

from __future__ import annotations

import contextlib
import json
import logging
import re
import threading
import time
import traceback
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from . import __version__

logger = logging.getLogger(__name__)

_START_TIME = time.monotonic()
_SAFE_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_SAFE_EXTRA_FIELDS = ("event", "request_id", "method", "route", "status_code", "duration_ms")
_ALLOWED_METHODS = frozenset({"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"})
_DEFAULT_MAX_ROUTES = 512


def uptime_seconds() -> float:
    """Seconds elapsed since this module was imported."""
    return round(max(0.0, time.monotonic() - _START_TIME), 3)


def _resolve_request_id(raw: str | None) -> str:
    """Propagate a safe alphanumeric request id (max 64 chars), else generate one."""
    if raw and _SAFE_REQUEST_ID_RE.fullmatch(raw):
        return raw
    return uuid.uuid4().hex


def _normalize_method(method: str | None) -> str:
    """Restrict HTTP methods to a fixed allowlist to prevent cardinality explosions."""
    if not method:
        return "OTHER"
    upper = method.upper()
    return upper if upper in _ALLOWED_METHODS else "OTHER"


class JsonLogFormatter(logging.Formatter):
    """Single-line JSON log formatter emitting only safe structured fields."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for key in _SAFE_EXTRA_FIELDS:
            value = getattr(record, key, None)
            if value is not None:
                payload[key] = value
        if record.exc_info and isinstance(record.exc_info, tuple):
            exc_type, _exc_value, exc_tb = record.exc_info
            if exc_type is not None:
                frames = [
                    {"file": frame.filename, "line": frame.lineno, "function": frame.name}
                    for frame in traceback.extract_tb(exc_tb)
                ]
                payload["exception"] = {"type": exc_type.__name__, "frames": frames}
        return json.dumps(payload, ensure_ascii=False, default=str)


@dataclass
class _RouteStat:
    count: int = 0
    total_duration_ms: float = 0.0
    max_duration_ms: float = 0.0


class MetricsRegistry:
    """Thread-safe in-memory HTTP metrics grouped by (method, route_template, status_class)."""

    def __init__(self, max_routes: int = _DEFAULT_MAX_ROUTES) -> None:
        self._lock = threading.Lock()
        self._max_routes = max_routes
        self._routes: dict[tuple[str, str, str], _RouteStat] = {}

    def record(self, method: str, route: str, status_code: int, duration_ms: float) -> None:
        norm_method = _normalize_method(method)
        status_class = f"{status_code // 100}xx"
        key = (norm_method, route, status_class)
        duration = max(0.0, float(duration_ms))
        with self._lock:
            stat = self._routes.get(key)
            if stat is None:
                if len(self._routes) >= self._max_routes:
                    key = ("OTHER", "overflow", status_class)
                    stat = self._routes.get(key)
                if stat is None:
                    stat = _RouteStat()
                    self._routes[key] = stat
            stat.count += 1
            stat.total_duration_ms += duration
            if duration > stat.max_duration_ms:
                stat.max_duration_ms = duration

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            items = sorted(self._routes.items(), key=lambda kv: kv[0])
            total = 0
            errors_4xx = 0
            errors_5xx = 0
            total_duration = 0.0
            max_duration = 0.0
            routes: list[dict[str, Any]] = []
            for (method, route, status_class), stat in items:
                total += stat.count
                if status_class == "4xx":
                    errors_4xx += stat.count
                elif status_class == "5xx":
                    errors_5xx += stat.count
                total_duration += stat.total_duration_ms
                if stat.max_duration_ms > max_duration:
                    max_duration = stat.max_duration_ms
                routes.append(
                    {
                        "method": method,
                        "route": route,
                        "status_class": status_class,
                        "count": stat.count,
                        "avg_duration_ms": round(stat.total_duration_ms / stat.count, 3) if stat.count else 0.0,
                        "max_duration_ms": round(stat.max_duration_ms, 3),
                    }
                )
        return {
            "total": total,
            "errors_4xx": errors_4xx,
            "errors_5xx": errors_5xx,
            "avg_duration_ms": round(total_duration / total, 3) if total else 0.0,
            "max_duration_ms": round(max_duration, 3),
            "routes": routes,
        }

    def summary(self) -> dict[str, Any]:
        with self._lock:
            total = 0
            errors_4xx = 0
            errors_5xx = 0
            total_duration = 0.0
            max_duration = 0.0
            for (_method, _route, status_class), stat in self._routes.items():
                total += stat.count
                if status_class == "4xx":
                    errors_4xx += stat.count
                elif status_class == "5xx":
                    errors_5xx += stat.count
                total_duration += stat.total_duration_ms
                if stat.max_duration_ms > max_duration:
                    max_duration = stat.max_duration_ms
        return {
            "total": total,
            "errors_4xx": errors_4xx,
            "errors_5xx": errors_5xx,
            "avg_duration_ms": round(total_duration / total, 3) if total else 0.0,
            "max_duration_ms": round(max_duration, 3),
        }

    def reset(self) -> None:
        with self._lock:
            self._routes.clear()


metrics = MetricsRegistry()


def _route_template(scope: Scope) -> str:
    route = scope.get("route")
    path = getattr(route, "path", None)
    return str(path) if isinstance(path, str) and path else "unmatched"


def _extract_request_id(scope: Scope) -> str | None:
    for key, value in scope.get("headers") or ():
        if key.lower() == b"x-request-id":
            return value.decode("latin-1")
    return None


class RequestObservabilityMiddleware:
    """Pure ASGI middleware that assigns X-Request-Id, records metrics, and emits structured logs.

    Passes non-HTTP scopes (websocket/lifespan) directly through and does not
    buffer streaming responses (MCP/NDJSON/SSE).
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_id = _resolve_request_id(_extract_request_id(scope))
        scope.setdefault("state", {})["request_id"] = request_id
        start = time.perf_counter()
        status_code = 500

        async def send_wrapper(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = int(message["status"])
                headers = [(k, v) for k, v in message.get("headers", ()) if k.lower() != b"x-request-id"]
                headers.append((b"x-request-id", request_id.encode("ascii")))
                message = {**message, "headers": headers}
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            duration_ms = round((time.perf_counter() - start) * 1000.0, 3)
            method = _normalize_method(scope.get("method"))
            route = _route_template(scope)
            metrics.record(method, route, status_code, duration_ms)
            logger.info(
                "http_request",
                extra={
                    "event": "http_request",
                    "request_id": request_id,
                    "method": method,
                    "route": route,
                    "status_code": status_code,
                    "duration_ms": duration_ms,
                },
            )


def _safe_rollback(db: Session) -> None:
    with contextlib.suppress(Exception):
        db.rollback()


def db_health(db: Session) -> dict[str, Any]:
    """Check database reachability and query latency without returning internal error text."""
    start = time.perf_counter()
    try:
        db.execute(text("SELECT 1"))
        status = "connected"
    except Exception as exc:
        logger.warning("Database health check failed: %s", type(exc).__name__)
        _safe_rollback(db)
        status = "error"
    latency_ms = round((time.perf_counter() - start) * 1000.0, 3)
    return {"status": status, "latency_ms": latency_ms}


def aggregate_counts(db: Session, org_id: str) -> dict[str, int] | None:
    """Org-scoped aggregate row counts only; zero PII or identifiers. Returns None on DB error."""
    try:
        meetings_count = int(
            db.execute(
                text("SELECT COUNT(*) FROM meetings WHERE org_id = :org_id"),
                {"org_id": org_id},
            ).scalar()
            or 0
        )
        approvals_count = int(
            db.execute(
                text("SELECT COUNT(*) FROM approvals WHERE org_id = :org_id"),
                {"org_id": org_id},
            ).scalar()
            or 0
        )
        return {"meetings": meetings_count, "approvals": approvals_count}
    except Exception as exc:
        logger.warning("Aggregate count query failed: %s", type(exc).__name__)
        _safe_rollback(db)
        return None


def snapshot(db: Session, org_id: str) -> dict[str, Any]:
    """Full system metrics snapshot scoped to ``org_id`` with no PII."""
    db_info = db_health(db)
    counts = aggregate_counts(db, org_id) if db_info["status"] == "connected" else None
    healthy = db_info["status"] == "connected" and counts is not None
    return {
        "status": "ok" if healthy else "degraded",
        "version": __version__,
        "uptime_seconds": uptime_seconds(),
        "db": db_info,
        "requests": metrics.snapshot(),
        "counts": counts,
    }
