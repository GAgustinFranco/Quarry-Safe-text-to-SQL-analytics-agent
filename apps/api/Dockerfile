# Quarry API image. Build context: apps/api. Runs migrations, then the API on $PORT.
FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.9 /uv /usr/local/bin/uv

# Mirror the repo layout: config.py resolves the repo root four levels above itself.
WORKDIR /srv/quarry/apps/api
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy PYTHONUNBUFFERED=1

COPY pyproject.toml uv.lock README.md ./
RUN uv sync --locked --no-dev --no-install-project
COPY alembic.ini ./
COPY migrations ./migrations
COPY src ./src
RUN uv sync --locked --no-dev

RUN useradd --create-home --uid 10001 quarry
USER quarry
ENV PATH="/srv/quarry/apps/api/.venv/bin:$PATH" ENVIRONMENT=prod
EXPOSE 8000
CMD ["sh", "-c", "alembic upgrade head && python -m quarry_api.agent.checkpoint && exec python -m quarry_api.serve --host 0.0.0.0 --port ${PORT:-8000}"]
