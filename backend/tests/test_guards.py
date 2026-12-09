"""Every route has one guard: open, the agent's API key, the key or a signed-in
handler, or a signed-in handler alone."""

from typing import cast

import pytest
from fastapi.routing import APIRoute, RouteContext, iter_route_contexts

from backend.dependencies import agent_key, agent_or_handler, signed_in_handler
from backend.main import app
from backend.tests.claim_requests import start
from backend.tests.settings_requests import STARTING
from backend.tests.sign_in import AGENT_KEY, DANA, WITH_THE_KEY, signed_in, with_key

OPEN = {"health"}
AGENT = {
    "start_claim",
    "record_step",
    "record_decision",
    "calculate_payout",
    "pay_claim",
    "fail_claim",
    "record_model_call",
    "record_work_time",
    "search_documents",
    "read_section",
    "get_version",
    "get_current_version",
    "get_security_check_model",
    "create_dispatch",
    "create_evaluation",
    "create_round_evaluation",
    "record_run_claims",
    "finish_run",
    "stop_runs",
    "create_round",
    "stop_rounds",
    "get_round",
    "get_improver_view",
    "record_change_proposal",
    "record_recipe_proposal",
    "record_review",
    "create_version",
    "create_recipe",
    "record_verdict",
    "record_improver_call",
    "finish_round",
}
SHARED = {
    "list_claims",
    "get_claim",
    "get_policy",
    "get_claim_history",
    "get_agent_api",
}
HANDLER = {
    "get_signed_in_handler",
    "list_steps",
    "get_latest_dispatch",
    "list_evaluations",
    "get_evaluation",
    "get_configuration",
    "get_version_details",
    "get_settings",
    "get_improvement",
    "get_recipe",
    "sign_off_claim",
    "start_dispatch",
    "start_evaluation",
    "start_round",
    "stop_round",
    "approve_proposal",
    "reject_proposal",
    "change_settings",
}

DECISION = {
    "decision": "approve",
    "payout": 420.0,
    "section": "Section 3, Trip Delay",
    "reason": "The delay was covered.",
}
WRONG_KEY = with_key("not-the-key")


def calls(dependant):
    """Every dependency a route's dependencies call, all the way down."""
    for dependency in dependant.dependencies:
        yield dependency.call
        yield from calls(dependency)


def api_routes() -> list[RouteContext]:
    """Every operation of the app, its routers' included."""
    return [
        context
        for context in iter_route_contexts(app.routes)
        if isinstance(context.original_route, APIRoute)
    ]


GUARDS = {agent_key: "agent", agent_or_handler: "shared", signed_in_handler: "handler"}


def guard(route: RouteContext) -> str:
    """Name the guard a route has, from what its dependencies call, or say it has
    more than one. The shared guard calls signed_in_handler inside it, so the
    handler's guard only counts on a route without the shared one."""
    called = set(calls(route.dependant))
    if agent_or_handler in called:
        called.discard(signed_in_handler)
    found = [name for check, name in GUARDS.items() if check in called]
    if len(found) > 1:
        return f"more than one: {found}"
    return found[0] if found else "open"


def agent_requests(client, headers: dict[str, str]):
    """Send a request to every route only the agent calls, with the headers given,
    and give each route's name and answer."""
    for context in api_routes():
        route = cast(APIRoute, context.original_route)
        if route.operation_id in AGENT:
            path = route.path.format(
                claim_id="CLM-1001",
                run_id="run-1",
                round_id="round-1",
                proposal_id="proposal-1",
                document="wording",
                number=1,
            )
            [method] = route.methods or set()
            yield route.operation_id, client.request(method, path, headers=headers)


def test_every_route_has_the_guard_the_table_gives_it():
    found = {route.operation_id: guard(route) for route in api_routes()}
    table = (
        dict.fromkeys(OPEN, "open")
        | dict.fromkeys(AGENT, "agent")
        | dict.fromkeys(SHARED, "shared")
        | dict.fromkeys(HANDLER, "handler")
    )
    assert found == table


def test_recording_a_decision_needs_the_key(client, anyone):
    start(client, "CLM-1001")
    path = "/api/claims/CLM-1001/decision"
    assert anyone.post(path, json=DECISION).status_code == 401
    assert anyone.post(path, json=DECISION, headers=WRONG_KEY).status_code == 401
    assert anyone.post(path, json=DECISION, headers=WITH_THE_KEY).status_code == 200


def test_a_claim_can_be_read_with_the_key_or_a_sign_in(anyone):
    path = "/api/claims/CLM-1001"
    assert anyone.get(path, headers=WITH_THE_KEY).status_code == 200
    assert anyone.get(path, headers=signed_in(DANA)).status_code == 200
    assert anyone.get(path).status_code == 401
    assert anyone.get(path, headers=WRONG_KEY).status_code == 401


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("POST", "/api/claims/CLM-1001/sign-off", None),
        ("POST", "/api/dispatches", {"agents": 3}),
        ("PUT", "/api/settings", STARTING),
    ],
)
def test_the_key_alone_cant_take_a_handlers_action(anyone, method, path, body):
    response = anyone.request(method, path, json=body, headers=WITH_THE_KEY)
    assert response.status_code == 401


def test_the_improvers_rounds_need_the_key(anyone):
    assert anyone.post("/api/rounds", json={"handler_id": "HND-01"}).status_code == 401
    review = {"verdict": "approved", "handler_id": "HND-01"}
    path = "/api/rounds/round-1/proposals/proposal-1/review"
    assert anyone.post(path, json=review).status_code == 401


def test_without_the_key_set_the_backend_refuses_every_agent_request(
    anyone, monkeypatch
):
    monkeypatch.delenv("UNDERCOVER_API_KEY")
    with anyone:
        claim = "/api/claims/CLM-1001"
        assert anyone.get(claim, headers=signed_in(DANA)).status_code == 200
        assert anyone.get(claim, headers=WITH_THE_KEY).status_code == 401
        for key in ("", AGENT_KEY, "anything"):
            for name, response in agent_requests(anyone, with_key(key)):
                assert response.status_code == 401, name


def test_the_health_check_is_open(anyone):
    assert anyone.get("/api/health").status_code == 200


def test_no_operation_takes_the_key_as_a_parameter(anyone):
    schema = anyone.get("/openapi.json").json()
    parameters = [
        parameter["name"].lower()
        for operations in schema["paths"].values()
        for operation in operations.values()
        for parameter in operation.get("parameters", [])
    ]
    assert "x-api-key" not in parameters
