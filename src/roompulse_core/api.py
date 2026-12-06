"""Hardened local operator/API surface over RoomPulse state."""

from __future__ import annotations

import secrets
import threading
import time
from importlib import resources
from typing import Any

from .agent import RoomPulseAgentService
from .control_loop import EMERGENCY_STOP_KEY, run_control_step
from .playback import GuardedPlaybackOrchestrator, SimulatedPlaybackAdapter
from .rewards import control_event_payload
from .room_state import EnvironmentalContext, ZoneMetrics
from .store import STORE_SCHEMA_VERSION, NodeStore

try:
    from fastapi import Request as OperatorRequest
except ImportError:  # pragma: no cover - create_app raises a clearer optional-extra error
    OperatorRequest = Any


class SlidingWindowRateLimiter:
    def __init__(self) -> None:
        self._events: dict[tuple[str, str], list[float]] = {}
        self._lock = threading.Lock()

    def allow(self, bucket: str, key: str, limit: int, window_seconds: float = 60.0) -> bool:
        now = time.monotonic()
        identity = (bucket, key)
        with self._lock:
            events = [at for at in self._events.get(identity, []) if now - at < window_seconds]
            if not events and identity in self._events:
                del self._events[identity]
            if len(events) >= limit:
                self._events[identity] = events
                return False
            if identity not in self._events and len(self._events) >= 4096:
                oldest = min(self._events, key=lambda item: self._events[item][-1] if self._events[item] else 0)
                del self._events[oldest]
            events.append(now)
            self._events[identity] = events
            return True

MAX_CONTROL_ZONES = 64


def create_app(
    store: NodeStore,
    operator_token: str | None = None,
    max_body_bytes: int = 65536,
    rate_limit_per_minute: int = 120,
    control_rate_limit_per_minute: int = 12,
):
    try:
        from fastapi import Depends, FastAPI, HTTPException, Request
        from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse
    except ImportError as exc:
        raise RuntimeError("install roompulse-core[api] for the operator API") from exc

    rate_limiter = SlidingWindowRateLimiter()

    app = FastAPI(
        title="RoomPulse local operator API",
        version="0.1.0",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    @app.middleware("http")
    async def hardening_middleware(request: Request, call_next):
        client_key = request.client.host if request.client else "local"
        if request.url.path != "/":
            bucket = "control-step" if request.url.path == "/control-step" else "api"
            limit = control_rate_limit_per_minute if bucket == "control-step" else rate_limit_per_minute
            if not rate_limiter.allow(bucket, client_key, limit):
                return JSONResponse(
                    {"detail": "rate limit exceeded"},
                    status_code=429,
                    headers={"Retry-After": "60"},
                )
        content_length = request.headers.get("content-length")
        if content_length:
            try:
                if int(content_length) > max_body_bytes:
                    return JSONResponse({"detail": "request body too large"}, status_code=413)
            except ValueError:
                return JSONResponse({"detail": "invalid content length"}, status_code=400)
        if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            body = bytearray()
            async for chunk in request.stream():
                if len(body) + len(chunk) > max_body_bytes:
                    return JSONResponse({"detail": "request body too large"}, status_code=413)
                body.extend(chunk)
            request._body = bytes(body)
        response = await call_next(request)
        app.state.request_count = getattr(app.state, "request_count", 0) + 1
        if response.status_code >= 500:
            app.state.error_count = getattr(app.state, "error_count", 0) + 1
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self'; "
            "connect-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'"
        )
        return response

    @app.exception_handler(Exception)
    async def unhandled_error(request: Request, exc: Exception):
        _ = request, exc
        return JSONResponse({"detail": "internal operator API error"}, status_code=500)

    def require_operator(request: OperatorRequest) -> None:
        if operator_token is None:
            return
        scheme, separator, credential = request.headers.get("authorization", "").partition(" ")
        if (
            scheme.lower() != "bearer"
            or not separator
            or not secrets.compare_digest(credential, operator_token)
        ):
            raise HTTPException(
                status_code=401,
                detail="operator bearer token required",
                headers={"WWW-Authenticate": "Bearer"},
            )

    @app.get("/", include_in_schema=False)
    def dashboard():
        html = resources.files("roompulse_core.static").joinpath("dashboard.html").read_text()
        return HTMLResponse(html)

    @app.get("/static/dashboard.css", include_in_schema=False)
    def dashboard_css():
        css = resources.files("roompulse_core.static").joinpath("dashboard.css").read_text()
        return PlainTextResponse(css, media_type="text/css")

    @app.get("/static/dashboard.js", include_in_schema=False)
    def dashboard_js():
        js = resources.files("roompulse_core.static").joinpath("dashboard.js").read_text()
        return PlainTextResponse(js, media_type="text/javascript")

    service = RoomPulseAgentService(store)

    @app.get("/health")
    def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "strict_serverless": True,
            "operator_authentication": operator_token is not None,
            "schema_version": store.schema_version(),
        }

    @app.get("/ready", dependencies=[Depends(require_operator)])
    def ready() -> dict[str, Any]:
        database_ok = store.ping()
        audit = store.verify_audit_chain()
        queue_failed = sum(1 for row in store.queue_entries() if row["status"] == "failed")
        ready = database_ok and store.schema_version() == STORE_SCHEMA_VERSION and audit["valid"]
        payload = {
            "status": "ready" if ready else "not-ready",
            "database": database_ok,
            "schema_version": store.schema_version(),
            "audit_valid": audit["valid"],
            "audit_entries": audit["entry_count"],
            "failed_publications": queue_failed,
        }
        if not ready:
            raise HTTPException(status_code=503, detail=payload)
        return payload


    @app.get("/metrics", dependencies=[Depends(require_operator)])
    def metrics() -> PlainTextResponse:
        catalog_counts = store.catalog_counts()
        queue_counts = store.queue_counts()
        audit = store.verify_audit_chain()
        lines = [
            "# HELP roompulse_http_requests_total Operator API responses handled.",
            "# TYPE roompulse_http_requests_total counter",
            f"roompulse_http_requests_total {int(getattr(app.state, 'request_count', 0))}",
            "# HELP roompulse_http_errors_total Operator API 5xx responses.",
            "# TYPE roompulse_http_errors_total counter",
            f"roompulse_http_errors_total {int(getattr(app.state, 'error_count', 0))}",
            "# HELP roompulse_catalog_artifacts Catalog artifacts by status.",
            "# TYPE roompulse_catalog_artifacts gauge",
        ]
        for status, count in sorted(catalog_counts.items()):
            lines.append(f'roompulse_catalog_artifacts{{status="{status}"}} {count}')
        lines.extend([
            "# HELP roompulse_publication_queue_entries Publication queue entries by status.",
            "# TYPE roompulse_publication_queue_entries gauge",
        ])
        for status, count in sorted(queue_counts.items()):
            lines.append(f'roompulse_publication_queue_entries{{status="{status}"}} {count}')
        lines.extend([
            "# HELP roompulse_audit_entries Hash-chained audit entries.",
            "# TYPE roompulse_audit_entries gauge",
            f"roompulse_audit_entries {int(audit['entry_count'])}",
            "# HELP roompulse_audit_valid Audit chain validity as 1 or 0.",
            "# TYPE roompulse_audit_valid gauge",
            f"roompulse_audit_valid {1 if audit['valid'] else 0}",
            "# HELP roompulse_emergency_stop_engaged Emergency-stop interlock state as 1 or 0.",
            "# TYPE roompulse_emergency_stop_engaged gauge",
            f"roompulse_emergency_stop_engaged {1 if store.get_node_state(EMERGENCY_STOP_KEY) == 'engaged' else 0}",
        ])
        return PlainTextResponse("\n".join(lines) + "\n", media_type="text/plain")

    @app.get("/catalog", dependencies=[Depends(require_operator)])
    def catalog(q: str = "", limit: int = 20) -> dict[str, Any]:
        return {"results": store.search(q, limit)}

    @app.get("/catalog/{artifact_id}", dependencies=[Depends(require_operator)])
    def artifact(artifact_id: str) -> dict[str, Any]:
        try:
            return service.get_public_artifact(artifact_id, agent_id="operator-api")
        except KeyError as exc:
            raise HTTPException(status_code=404, detail="unknown artifact") from exc

    @app.get("/queue", dependencies=[Depends(require_operator)])
    def queue() -> dict[str, Any]:
        return {"results": store.queue_entries()}

    @app.get("/emergency-stop", dependencies=[Depends(require_operator)])
    def emergency_stop_state() -> dict[str, Any]:
        return {"engaged": store.get_node_state(EMERGENCY_STOP_KEY) == "engaged"}

    @app.post("/emergency-stop/engage", dependencies=[Depends(require_operator)])
    def emergency_stop_engage() -> dict[str, Any]:
        store.set_node_state(EMERGENCY_STOP_KEY, "engaged")
        store.audit("operator-api", "emergency-stop-engaged", {"source": "operator-api"})
        return {"engaged": True}

    @app.post("/emergency-stop/release", dependencies=[Depends(require_operator)])
    def emergency_stop_release() -> dict[str, Any]:
        store.set_node_state(EMERGENCY_STOP_KEY, "released")
        store.audit("operator-api", "emergency-stop-released", {"source": "operator-api"})
        return {"engaged": False}

    @app.post("/control-step", dependencies=[Depends(require_operator)])
    def control_step(zones: list[ZoneMetrics], context: EnvironmentalContext | None = None) -> dict:
        """Run one guarded simulated control step; real playback adapters are not implicit."""
        if len(zones) > MAX_CONTROL_ZONES:
            raise HTTPException(status_code=422, detail="too many zones in one control step")
        result = run_control_step(
            zones,
            context or EnvironmentalContext(),
            GuardedPlaybackOrchestrator(SimulatedPlaybackAdapter()),
            check_resources=False,
            safety_interlock=lambda: store.get_node_state(EMERGENCY_STOP_KEY) == "engaged",
        )
        store.record_control_event(control_event_payload(result), None)
        store.audit(
            "operator-api",
            "control-step-simulated",
            {"action": result["decision"]["action"], "adapter": result["playback_result"]["adapter"]},
        )
        return result

    @app.get("/control-events", dependencies=[Depends(require_operator)])
    def control_events(limit: int = 50) -> dict[str, Any]:
        return {"results": store.control_events(limit)}

    @app.get("/audit", dependencies=[Depends(require_operator)])
    def audit(limit: int = 50) -> dict[str, Any]:
        return {"results": store.audit_entries(limit)}

    @app.get("/audit/verify", dependencies=[Depends(require_operator)])
    def audit_verify() -> dict[str, Any]:
        return store.verify_audit_chain()

    return app
