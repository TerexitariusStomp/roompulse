"""Optional Model Context Protocol adapter over RoomPulseAgentService."""

from __future__ import annotations

import json

from .agent import RoomPulseAgentService


def create_mcp_server(service: RoomPulseAgentService):
    try:
        from mcp.server.fastmcp import FastMCP
    except (ImportError, ModuleNotFoundError):
        try:
            from mcp.server.mcpserver import MCPServer as FastMCP
        except ImportError as exc:
            raise RuntimeError("install roompulse-core[mcp] to use the MCP adapter") from exc

    server = FastMCP("roompulse")

    @server.tool()
    def tool_manifest() -> dict:
        """Return the pinned RoomPulse agent tool manifest and schema hash."""
        return service.tool_manifest()

    @server.tool()
    def search_public_catalog(query: str = "", limit: int = 20, agent_id: str = "mcp-agent") -> dict:
        """Search public anonymized artifact metadata in the local replicated catalog."""
        return service.search_public_catalog(query=query, limit=limit, agent_id=agent_id)

    @server.tool()
    def get_public_artifact(artifact_id: str, agent_id: str = "mcp-agent") -> dict:
        """Fetch one public anonymized artifact by content identifier."""
        return service.get_public_artifact(artifact_id=artifact_id, agent_id=agent_id)

    @server.tool()
    def submit_artifact_proposal(artifact_json: str, agent_id: str = "mcp-agent") -> dict:
        """Submit a signed privacy-safe artifact proposal; never publishes automatically."""
        return service.submit_artifact_proposal(
            artifact_json=artifact_json,
            agent_id=agent_id,
        )

    @server.tool()
    def publication_privacy_preview(artifact_id: str, agent_id: str = "mcp-agent") -> dict:
        """Preview whether a local artifact passes deterministic publication privacy checks."""
        return service.publication_privacy_preview(
            artifact_id=artifact_id, agent_id=agent_id
        )

    return server


def serve_stdio(service: RoomPulseAgentService) -> None:
    server = create_mcp_server(service)
    server.run()


def dumps_json(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"))
