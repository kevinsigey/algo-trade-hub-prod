"""Serve the built War Room SPA from the API container (same origin: no CORS, no second app)."""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.staticfiles import StaticFiles


class SPAStaticFiles(StaticFiles):
    """Static files that fall back to index.html so client-side routes survive a refresh.

    API paths never fall back: an unknown /api/... stays a 404.
    """

    def file_response(self, full_path, *args, **kwargs):
        """The page itself is re-checked on every visit (a 304 when unchanged). With no header,
        browsers kept an old build for hours after a deploy. The hashed assets can stay cached."""
        response = super().file_response(full_path, *args, **kwargs)
        if str(full_path).endswith(".html"):
            response.headers["Cache-Control"] = "no-cache"
        return response

    async def get_response(self, path: str, scope):
        try:
            response = await super().get_response(path, scope)
        except StarletteHTTPException as exc:
            if exc.status_code != 404 or path.startswith("api"):
                raise
            return await super().get_response("index.html", scope)
        if response.status_code == 404 and not path.startswith("api"):
            return await super().get_response("index.html", scope)
        return response


def mount_frontend(app: FastAPI, dist: Path) -> bool:
    if not (dist / "index.html").is_file():
        return False
    app.mount("/", SPAStaticFiles(directory=dist, html=True), name="frontend")
    return True
