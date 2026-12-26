"""pyproject.toml is the dependency source of truth; requirements-web.txt
(the file baked into the Docker image) must not drift from it."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _spec_name(spec: str) -> tuple[str, str]:
    match = re.match(r"^([A-Za-z0-9_.-]+)(?:\[[^\]]*\])?\s*(.*)$", spec.strip())
    assert match, spec
    return _norm(match.group(1)), match.group(2).strip()


def test_requirements_web_pins_match_pyproject_core():
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    core = dict(_spec_name(s) for s in data["project"]["dependencies"])

    pinned: dict[str, str] = {}
    for line in (ROOT / "requirements-web.txt").read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        name, spec = _spec_name(line)
        if spec.startswith("=="):
            pinned[name] = spec
    assert pinned, "no pins parsed from requirements-web.txt"
    for name, spec in pinned.items():
        assert core.get(name) == spec, (
            f"{name}: requirements-web.txt pins {spec} but pyproject core "
            f"declares {core.get(name)!r}; update both together")


def test_pytest_and_ruff_are_not_runtime_dependencies():
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    core_names = {_spec_name(s)[0] for s in data["project"]["dependencies"]}
    assert "pytest" not in core_names
    assert "ruff" not in core_names
    dev_names = {_spec_name(s)[0]
                 for s in data["project"]["optional-dependencies"]["dev"]}
    assert {"pytest", "ruff", "httpx"} <= dev_names
