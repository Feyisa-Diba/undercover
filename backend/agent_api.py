"""The claim agent's own API: an OpenAPI document with only the operations the claim
agent uses, which the AgentCore Gateway turns into its tools. It's built from the
app's own routes, so each tool keeps its operation's id, docstring and inputs; the
deployment adds the app's address."""

from typing import Any

from fastapi import APIRouter, Request
from fastapi.openapi.utils import get_openapi
from fastapi.routing import iter_route_contexts

from backend.dependencies import AgentOrHandler

AGENT_OPERATIONS = {
    "get_claim",
    "get_policy",
    "get_claim_history",
    "search_documents",
    "read_section",
    "calculate_payout",
    "record_decision",
    "pay_claim",
}

router = APIRouter()


@router.get(
    "/api/agent/openapi.json",
    operation_id="get_agent_api",
    dependencies=[AgentOrHandler],
)
def get_agent_api(request: Request) -> dict[str, Any]:
    """Get the OpenAPI document of the claim agent's operations, for its tools."""
    app = request.app
    routes = [
        route
        for route in iter_route_contexts(app.routes)
        if getattr(route, "operation_id", None) in AGENT_OPERATIONS
    ]
    return get_openapi(
        title=f"{app.title} claim agent",
        version=app.version,
        openapi_version=app.openapi_version,
        routes=routes,
    )
