# syntax=docker/dockerfile:1

FROM python:3.12-slim AS builder
COPY --from=ghcr.io/astral-sh/uv:0.11 /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never
WORKDIR /app

# Dependencies first so they are cached independently of source changes.
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-install-project

COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-editable


FROM python:3.12-slim AS runtime
RUN useradd --create-home --uid 1000 flowcore
COPY --from=builder --chown=flowcore:flowcore /app/.venv /app/.venv
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1
USER flowcore
WORKDIR /app
# Migrations ship in the image; compose runs them in a one-shot service before the API.
COPY alembic.ini ./
COPY alembic ./alembic
EXPOSE 8000

# One image for every process; compose selects api, worker or scheduler via command.
CMD ["uvicorn", "flowcore.main:app", "--host", "0.0.0.0", "--port", "8000"]
