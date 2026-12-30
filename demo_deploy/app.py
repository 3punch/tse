"""Self-contained read-only demo service for WorkBuddy Sites deployment.

Serves a static snapshot of the local project's data plus a small read-only
frontend on a single HTTP port. No database, no credentials, no order path,
no buy/sell advice. Refresh snapshot.json and redeploy to update the demo.
"""

from __future__ import annotations

import json
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

ROOT = Path(__file__).resolve().parent
SNAPSHOT = ROOT / "snapshot.json"
STATIC = ROOT / "static"

app = FastAPI(title="همراه سرمایه — نمایش فقطخواندنی", docs_url=None, redoc_url=None)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET", "OPTIONS"],
    allow_headers=["Content-Type"],
)
app.mount("/static", StaticFiles(directory=str(STATIC)), name="static")


@app.get("/api/demo/snapshot")
@app.get("/snapshot.json")
def snapshot():
    data = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    return JSONResponse(data)


@app.get("/api/health")
def health():
    return {"ok": True, "mode": "read-only-snapshot"}


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html", media_type="text/html; charset=utf-8")


if __name__ == "__main__":
    import os
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", "8000")))
