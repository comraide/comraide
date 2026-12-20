FROM node:24-alpine AS admin-ui-build

WORKDIR /build
COPY admin-ui/package.json admin-ui/package-lock.json ./
RUN npm ci --ignore-scripts
COPY admin-ui ./
RUN npm run build

FROM node:24-alpine AS user-ui-build

WORKDIR /build
COPY user-ui/package.json user-ui/package-lock.json ./
RUN npm ci --ignore-scripts
COPY user-ui ./
RUN npm run build

FROM python:3.15.3-slim

LABEL org.opencontainers.image.source="https://github.com/comraide/comraide"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1 \
    PATH="/app/.venv/bin:${PATH}" \
    WEB_STATIC_DIR=/app/admin-ui-dist

WORKDIR /app
RUN pip install --no-cache-dir uv==0.13.13 \
    && useradd --create-home --uid 10001 appuser

COPY pyproject.toml uv.lock README.md alembic.ini ./
COPY alembic ./alembic
COPY src ./src
RUN uv sync --frozen --no-dev --no-editable \
    && chown -R appuser:appuser /app
COPY --from=admin-ui-build --chown=appuser:appuser /build/dist ./admin-ui-dist
COPY --from=user-ui-build --chown=appuser:appuser /build/dist ./user-ui-dist

USER appuser
CMD ["python", "-m", "comraide.telegram"]
