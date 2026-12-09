"""The dashboard's build, served by the backend when it has been built, as on Lambda
and on a web server."""

from http import HTTPStatus
from pathlib import Path

from fastapi import FastAPI
from starlette.exceptions import HTTPException
from starlette.responses import Response
from starlette.routing import Match, Mount
from starlette.staticfiles import StaticFiles
from starlette.types import Scope

DASHBOARD = Path(__file__).resolve().parent.parent / "dashboard" / "dist"
DASHBOARD_ROUTE = "dashboard"


def under(scope: Scope, prefix: str) -> bool:
    """Say whether a request's path is the prefix given or under it. The mount is at
    /, so the path inside it is the request's path."""
    path = scope["path"]
    return path == prefix or path.startswith(f"{prefix}/")


class DashboardFiles(StaticFiles):
    """The build's files at their own paths, and index.html for any other path, so
    the dashboard's pages load on a refresh. A missing file under /assets/, such as
    a chunk from an older build, gets a 404."""

    async def get_response(self, path: str, scope: Scope) -> Response:
        try:
            return await super().get_response(path, scope)
        except HTTPException as error:
            if error.status_code != HTTPStatus.NOT_FOUND or under(scope, "/assets"):
                raise
            return await super().get_response("index.html", scope)


class DashboardMount(Mount):
    """The dashboard's mount at /, which never takes /api or a path under it, so the
    app answers those as it does without a build: an unknown one with its 404 in
    JSON, and a route asked with the wrong method with its 405."""

    def matches(self, scope: Scope) -> tuple[Match, Scope]:
        if scope["type"] == "http" and under(scope, "/api"):
            return Match.NONE, {}
        return super().matches(scope)


def serve_dashboard(app: FastAPI, directory: Path = DASHBOARD) -> None:
    """Serve the dashboard's build at / after every route of the app, when it has
    been built; without it, the app runs as it does for npm run dev."""
    if directory.is_dir():
        files = DashboardFiles(directory=directory)
        app.router.routes.append(DashboardMount("/", app=files, name=DASHBOARD_ROUTE))
