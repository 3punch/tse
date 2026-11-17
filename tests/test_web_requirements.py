"""Guard the slim web image's runtime dependency contract."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_web_requirements_include_websocket_support():
    """The UI has /ws; plain uvicorn silently 404s without websockets/ wsproto."""
    text = (ROOT / "requirements-web.txt").read_text(encoding="utf-8")
    assert "uvicorn[standard]" in text or "websockets" in text


def test_web_requirements_stay_slim():
    text = (ROOT / "requirements-web.txt").read_text(encoding="utf-8")
    code = "\n".join(line.split("#", 1)[0] for line in text.splitlines())
    for heavy in ("catboost", "torch", "transformers", "optuna"):
        assert heavy not in code
