"""HTTP wrapper for the sandbox service used by Docker Compose.

    python -m live.sandbox.server        # listens on 0.0.0.0:8080

It exposes only /health and /run. The container has no published port; the web
service reaches it over the internal Compose network.
"""

from __future__ import annotations

import uvicorn
from fastapi import FastAPI

from live.sandbox.limits import limits_label
from live.sandbox.runner import run_script

app = FastAPI(title="TSE Script Sandbox", docs_url=None, redoc_url=None)


@app.get("/health")
def health() -> dict:
    return {"ok": True, "limits": limits_label()}


@app.post("/run")
async def run(payload: dict) -> dict:
    script = payload.get("script", "")
    context = payload.get("context") or {}
    timeout = payload.get("timeout_s")
    if not isinstance(script, str) or not isinstance(context, dict):
        return {"ok": False, "result": None, "stdout": "", "stderr": "",
                "error": {"type": "ValueError", "message": "invalid payload"},
                "stats": {"wall_s": 0.0, "limits": limits_label()}}
    return run_script(script, context=context, timeout_s=timeout)


def main() -> None:
    uvicorn.run(app, host="0.0.0.0", port=8080, log_level="warning")


if __name__ == "__main__":
    main()
