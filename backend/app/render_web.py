"""Serve the Vite build and Company Brain API on a single origin."""

from pathlib import Path

from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.main import app


DIST = Path(__file__).resolve().parent.parent / "frontend_dist"


@app.get("/", include_in_schema=False)
@app.get("/projects", include_in_schema=False)
@app.get("/projects/{path:path}", include_in_schema=False)
@app.get("/opportunities", include_in_schema=False)
@app.get("/opportunities/{path:path}", include_in_schema=False)
def serve_frontend() -> FileResponse:
    return FileResponse(DIST / "index.html", headers={"Cache-Control": "no-cache"})


# API and page routes are registered before the mount for built assets.
app.mount("/", StaticFiles(directory=DIST), name="frontend_assets")
