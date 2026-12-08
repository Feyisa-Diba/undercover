"""The connection to the UnderCover backend: its address, the one HTTP client, and how
a request is sent with the agent's API key and refused. The claim agent's API and the
improver's API both send their requests through it."""

import os
from typing import Any

import httpx

BACKEND_URL = os.getenv("UNDERCOVER_API", "http://127.0.0.1:8000")

# Retries a refused connection for about 7 seconds, while the backend starts.
backend = httpx.Client(
    base_url=f"{BACKEND_URL}/api",
    timeout=30,
    transport=httpx.HTTPTransport(retries=5),
)


class Refused(Exception):
    """The backend refused a request, with its status code and reason."""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(f"{status_code}: {detail}")
        self.status_code, self.detail = status_code, detail

    @property
    def answer(self) -> str:
        """The refusal as a model is answered with it."""
        return f"Refused: {self.detail}"


class MissingKey(Exception):
    """The agent's API key isn't set, so the backend would refuse every request."""


def api_key() -> str:
    """Return the agent's API key, or raise MissingKey when it isn't set."""
    key = os.getenv("UNDERCOVER_API_KEY")
    if not key:
        raise MissingKey("UNDERCOVER_API_KEY is missing: add it to .env")
    return key


def require_key() -> None:
    """Raise MissingKey unless the agent's API key is set, before any work starts."""
    api_key()


def call(method: str, path: str, **request: Any) -> Any:
    """Send one request to the backend with the agent's API key, and return its JSON,
    or raise Refused. The key is read as each request is sent, so it's there however
    late .env was loaded."""
    headers = {"X-API-Key": api_key()}
    response = backend.request(method, path, headers=headers, **request)
    if response.is_error:
        raise Refused(response.status_code, response.json()["detail"])
    return response.json()
