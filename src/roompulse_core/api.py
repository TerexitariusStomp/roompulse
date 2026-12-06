"""Minimal operator/API surface over local RoomPulse state."""

from __future__ import annotations

from importlib import resources
from typing import Any

from .agent import RoomPulseAgentService
from .control_loop import run_control_step
from .playback import GuardedPlaybackOrchestrator, SimulatedPlaybackAdapter
from .rewards import control_event_payload
from .room_state import EnvironmentalContext, ZoneMetrics
from .store import NodeStore


def create_app(store: NodeStore):
    try:
        from fastapi import FastAPI
    except ImportError as exc:
        raise RuntimeError("install roompulse-core[api] for the operator API") from exc

    app = FastAPI(title="RoomPulse local operator API", version="0.1.0")

    @app.get("/", include_in_schema=False)
    def dashboard():
        from fastapi.responses import HTMLResponse

        html = resources.files("roompulse_core.static").joinpath("dashboard.html").read_text()
        return HTMLResponse(html)
    service = RoomPulseAgentService(store)

    @app.get("/health")
    def health() -> dict[str, Any]:
        return {"status": "ok", "strict_serverless": True}

    @app.get("/catalog")
    def catalog(q: str = "", limit: int = 20) -> dict[str, Any]:
        return {"results": store.search(q, limit)}

    @app.get("/catalog/{artifact_id}")
    def artifact(artifact_id: str) -> dict[str, Any]:
        return service.get_public_artifact(artifact_id, agent_id="operator-api")

    @app.get("/queue")
    def queue() -> dict[str, Any]:
        return {"results": store.queue_entries()}


    @app.post("/control-step")
    def control_step(zones: list[ZoneMetrics], context: EnvironmentalContext | None = None) -> dict:
        """Run one guarded simulated control step; real playback adapters are not implicit."""
        result = run_control_step(
            zones,
            context or EnvironmentalContext(),
            GuardedPlaybackOrchestrator(SimulatedPlaybackAdapter()),
            check_resources=False,
        )
        store.record_control_event(control_event_payload(result), None)
        store.audit(
            "operator-api",
            "control-step-simulated",
            {"action": result["decision"]["action"], "adapter": result["playback_result"]["adapter"]},
        )
        return result

    @app.get("/control-events")
    def control_events(limit: int = 50) -> dict[str, Any]:
        return {"results": store.control_events(limit)}

    @app.get("/audit")
    def audit(limit: int = 50) -> dict[str, Any]:
        return {"results": store.audit_entries(limit)}

    @app.get("/audit/verify")
    def audit_verify() -> dict[str, Any]:
        return store.verify_audit_chain()

    return app
