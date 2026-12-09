import httpx
import pytest

from agent import connection
from agent.connection import MissingKey


@pytest.fixture
def sent(monkeypatch):
    """Answer the agent's requests here, keeping each request sent."""
    requests: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"status": "ok"})

    stand_in = httpx.Client(
        base_url=str(connection.backend.base_url),
        transport=httpx.MockTransport(answer),
    )
    monkeypatch.setattr(connection, "backend", stand_in)
    return requests


def test_every_request_carries_the_key_set_after_the_module_was_imported(
    sent, monkeypatch
):
    monkeypatch.setenv("UNDERCOVER_API_KEY", "a-key-set-late")
    assert connection.call("GET", "/health") == {"status": "ok"}
    [request] = sent
    assert request.headers["X-API-Key"] == "a-key-set-late"


def test_without_the_key_no_request_is_sent(sent, monkeypatch):
    monkeypatch.delenv("UNDERCOVER_API_KEY")
    with pytest.raises(MissingKey, match="UNDERCOVER_API_KEY is missing"):
        connection.call("GET", "/health")
    assert sent == []
