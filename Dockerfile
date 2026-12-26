# Two targets from one image: the workbench and the script sandbox.
# Data, models, paper.db and user settings are NEVER copied into the image;
# they are bind-mounted so the image stays small and state survives restarts.

# Pinned patch version for reproducible builds; bump deliberately (the
# research numbers were produced on 3.11/3.13 with the pins below).
FROM python:3.13.5-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app:/app/src
WORKDIR /app

# requirements-web.txt is the image lockfile; pyproject.toml [project]
# dependencies mirror it and tests/test_dependency_pins.py guards drift.
COPY requirements-web.txt ./
RUN pip install --no-cache-dir -r requirements-web.txt

COPY live/ ./live/
COPY src/ ./src/
COPY configs/frozen_rule.yaml ./configs/frozen_rule.yaml
COPY configs/user_settings.json.example ./configs/user_settings.json.example
COPY configs/example_rule.json ./configs/example_rule.json
COPY configs/symbol_profiles.json ./configs/symbol_profiles.json
COPY scripts/phase1_features.py ./scripts/phase1_features.py

RUN groupadd --system tse && useradd --system --gid tse --create-home tse \
    && mkdir -p /app/configs/user_artifacts /app/reports/user_scripts \
    && chown -R tse:tse /app

FROM base AS web
USER tse
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=3)" || exit 1
CMD ["python", "-m", "live.api"]

FROM base AS sandbox
USER tse
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/health', timeout=3)" || exit 1
CMD ["python", "-m", "live.sandbox.server"]
