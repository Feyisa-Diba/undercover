"""The FastAPI dependencies the backend's routers share: the database, the guards on
every route (the agent's API key, the handler signed in, or either), and the senior
handler an action needs."""

import os
import secrets
from collections.abc import Callable, Iterator
from typing import Annotated

from fastapi import Depends, HTTPException
from fastapi.security import APIKeyHeader, HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import Connection, select

from backend import auth
from backend.database import engine, handlers
from backend.lookups import current_settings
from backend.models import Handler
from backend.money import dollars

SIGN_IN_OUT_OF_REACH = "Sign-in can't be checked: Supabase is out of reach"
NOT_SIGNED_IN = "The sign-in isn't valid. Please sign in again."


def database() -> Iterator[Connection]:
    """Open the database for one request, in a transaction committed at its end."""
    with engine().begin() as connection:
        yield connection


# Committed before the response is sent and before any background task runs.
Database = Annotated[Connection, Depends(database, scope="function")]

# Reads the access token from the Authorization header, or gives None without one,
# which signed_in_handler refuses.
bearer = HTTPBearer(auto_error=False)


def signed_in_handler(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    db: Database,
) -> Handler:
    """Return the handler signed in with the request's token, or raise a 401 when
    there's no token or it isn't valid, or a 403 when no handler has its email."""
    try:
        if credentials is None:
            raise auth.NotSignedIn
        email = auth.email_of(credentials.credentials)
    except auth.NotSignedIn as error:
        raise HTTPException(
            401, NOT_SIGNED_IN, headers={"WWW-Authenticate": "Bearer"}
        ) from error
    except auth.OutOfReach as error:
        raise HTTPException(503, SIGN_IN_OUT_OF_REACH) from error
    row = db.execute(select(handlers).where(handlers.c.email == email)).mappings()
    handler = row.first()
    if handler is None:
        raise HTTPException(403, f"{email} isn't one of our claims handlers")
    return Handler(**handler)


SignedIn = Annotated[Handler, Depends(signed_in_handler)]

NO_AGENT_KEY = "The request needs the agent's API key"

# Reads the agent's key from its header as a security scheme, so the key is never one
# of an operation's parameters, which the Gateway would make an input of its tools.
# Without the header it gives None, and the guards below answer.
api_key = APIKeyHeader(name="X-API-Key", auto_error=False)


def is_the_agents_key(key: str | None) -> bool:
    """Say whether a key is the agent's, as UNDERCOVER_API_KEY has it now; no key is
    the agent's when the variable isn't set."""
    expected = os.getenv("UNDERCOVER_API_KEY")
    if not expected or key is None:
        return False
    return secrets.compare_digest(key.encode(), expected.encode())


def agent_key(key: Annotated[str | None, Depends(api_key)]) -> None:
    """Refuse a request without the agent's API key with a 401."""
    if not is_the_agents_key(key):
        raise HTTPException(401, NO_AGENT_KEY)


def agent_or_handler(
    key: Annotated[str | None, Depends(api_key)],
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    db: Database,
) -> None:
    """Let a request with the agent's API key through, or else one from a signed-in
    handler; refuse anything else as signed_in_handler does."""
    if not is_the_agents_key(key):
        signed_in_handler(credentials, db)


# The guards, one on every route but the health check.
AgentOnly = Depends(agent_key)
AgentOrHandler = Depends(agent_or_handler)
HandlerOnly = Depends(signed_in_handler)


def senior(action: str) -> Callable[[Handler, Connection], Handler]:
    """Make the dependency for an action only a handler who can sign off payouts
    over the limit may take: it returns the signed-in handler, or raises a 403 that
    names the action and says why."""

    def senior_handler(handler: SignedIn, db: Database) -> Handler:
        refuse_unless_senior(db, handler, action)
        return handler

    return senior_handler


def refuse_unless_senior(db: Connection, handler: Handler, action: str) -> None:
    """Raise a 403 that names the action and says why, unless the handler can sign
    off payouts over the limit."""
    if not handler.can_approve_over_limit:
        limit = dollars(current_settings(db).approval_limit)
        raise HTTPException(
            403,
            f"Only a handler who can sign off payouts over {limit} can {action}. "
            f"{handler.name} can't.",
        )
