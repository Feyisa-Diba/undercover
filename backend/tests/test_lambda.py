"""The app on Lambda: its handler, the dashboard's build and a connection per
request."""

import asyncio
import json
from dataclasses import dataclass

import pytest
from mangum.types import LambdaCognitoIdentity, LambdaMobileClientContext
from sqlalchemy import event
from sqlalchemy.engine import make_url
from sqlalchemy.pool import NullPool, QueuePool

from backend.dashboard_files import DASHBOARD_ROUTE, serve_dashboard
from backend.database import CONNECTIONS, engine_for
from backend.main import app, handler

INDEX = "<!doctype html><title>UnderCover</title>"
SCRIPT = "console.log('dashboard');"
POOLER = make_url("postgresql+psycopg://postgres.ref:secret@pooler.test:6543/postgres")


def function_url_event(path, accept="*/*", method="GET"):
    """A request as a Lambda Function URL sends it, in payload format 2.0."""
    return {
        "version": "2.0",
        "routeKey": "$default",
        "rawPath": path,
        "rawQueryString": "",
        "headers": {"host": "app.lambda-url.us-east-1.on.aws", "accept": accept},
        "requestContext": {
            "accountId": "anonymous",
            "apiId": "app",
            "domainName": "app.lambda-url.us-east-1.on.aws",
            "http": {
                "method": method,
                "path": path,
                "protocol": "HTTP/1.1",
                "sourceIp": "203.0.113.1",
                "userAgent": "test",
            },
            "requestId": "request",
            "stage": "$default",
            "time": "08/Dec/2026:12:00:00 +0000",
            "timeEpoch": 0,
        },
        "isBase64Encoded": False,
    }


@dataclass
class Context:
    """The context Lambda passes the handler, which the app never reads."""

    function_name: str = "undercover-app"
    function_version: str = "$LATEST"
    invoked_function_arn: str = "arn:aws:lambda:us-east-1:0:function:undercover-app"
    memory_limit_in_mb: int = 1024
    aws_request_id: str = "request"
    log_group_name: str = "/aws/lambda/undercover-app"
    log_stream_name: str = "stream"
    identity: LambdaCognitoIdentity | None = None
    client_context: LambdaMobileClientContext | None = None

    def get_remaining_time_in_millis(self) -> int:
        return 30_000


def invoke(path, accept="*/*", method="GET"):
    """Call the handler as Lambda does, on an event loop of its own: on Lambda,
    Mangum sets one up as the function starts, and the other tests close theirs."""
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        return handler(function_url_event(path, accept, method), Context())
    finally:
        asyncio.set_event_loop(None)
        loop.close()


def without_a_build(monkeypatch):
    """Take away for one test any build of the dashboard's this machine has."""
    routes = [
        r for r in app.router.routes if getattr(r, "name", None) != DASHBOARD_ROUTE
    ]
    monkeypatch.setattr(app.router, "routes", routes)


@pytest.fixture
def stand_in_build(tmp_path, monkeypatch):
    """A dashboard build in a temporary folder, served by the app for one test."""
    (tmp_path / "index.html").write_text(INDEX, encoding="utf-8")
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "app.js").write_text(SCRIPT, encoding="utf-8")
    without_a_build(monkeypatch)
    serve_dashboard(app, tmp_path)


def test_the_handler_answers_a_function_url_request():
    response = invoke("/api/health")
    assert response["statusCode"] == 200
    assert json.loads(response["body"]) == {"status": "ok"}


@pytest.mark.usefixtures("stand_in_build")
@pytest.mark.parametrize("path", ["/", "/scoreboard", "/claims/CLM-1001"])
def test_the_dashboard_s_pages_get_its_index(path):
    response = invoke(path, accept="text/html")
    assert (response["statusCode"], response["body"]) == (200, INDEX)


@pytest.mark.usefixtures("stand_in_build")
def test_the_build_s_files_are_served_at_their_own_paths():
    response = invoke("/assets/app.js")
    assert (response["statusCode"], response["body"]) == (200, SCRIPT)


@pytest.mark.usefixtures("stand_in_build")
@pytest.mark.parametrize("accept", ["*/*", "text/html"])
def test_an_unknown_api_path_still_gets_a_json_404(accept):
    response = invoke("/api/nothing", accept)
    assert response["statusCode"] == 404
    assert json.loads(response["body"]) == {"detail": "Not Found"}


@pytest.mark.usefixtures("stand_in_build")
@pytest.mark.parametrize(
    ("method", "path", "status", "detail"),
    [
        ("POST", "/api/nothing", 404, "Not Found"),
        ("GET", "/api", 404, "Not Found"),
        ("GET", "/api/claims/CLM-1001/payment", 405, "Method Not Allowed"),
    ],
)
def test_every_api_path_answers_as_it_does_without_a_build(
    method, path, status, detail
):
    response = invoke(path, "text/html", method)
    assert response["statusCode"] == status
    assert json.loads(response["body"]) == {"detail": detail}


@pytest.mark.usefixtures("stand_in_build")
def test_a_missing_asset_gets_a_404_not_the_index():
    response = invoke("/assets/old-chunk.js")
    assert response["statusCode"] == 404


def test_without_a_build_the_app_runs_as_it_does_for_npm_run_dev(
    anyone, tmp_path, monkeypatch
):
    without_a_build(monkeypatch)
    routes = len(app.routes)
    serve_dashboard(app, tmp_path / "dist")
    assert len(app.routes) == routes
    response = anyone.get("/")
    assert (response.status_code, response.json()) == (404, {"detail": "Not Found"})


class Stop(Exception):
    """Stops a connection before it reaches the network."""


@pytest.fixture
def fresh_engines():
    engine_for.cache_clear()
    yield
    engine_for.cache_clear()


@pytest.mark.usefixtures("fresh_engines")
def test_on_lambda_each_request_opens_its_own_connection_without_prepared_statements(
    monkeypatch,
):
    monkeypatch.setenv("AWS_LAMBDA_FUNCTION_NAME", "undercover-app")
    db = engine_for(POOLER)
    assert isinstance(db.pool, NullPool)
    sent = []

    @event.listens_for(db, "do_connect")
    def stop(dialect, record, cargs, cparams):
        sent.append(cparams)
        raise Stop

    with pytest.raises(Stop):
        db.connect()
    assert sent[0]["prepare_threshold"] is None


@pytest.mark.usefixtures("fresh_engines")
def test_off_lambda_postgres_keeps_its_pool(monkeypatch):
    monkeypatch.delenv("AWS_LAMBDA_FUNCTION_NAME", raising=False)
    db = engine_for(POOLER)
    assert isinstance(db.pool, QueuePool)
    assert db.pool.size() == CONNECTIONS
