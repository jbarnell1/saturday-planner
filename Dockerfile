# Saturday Planner: the web app and its scheduler in one small container.
#   docker build -t saturday-planner .
FROM python:3.12-slim-bookworm

ARG UV_VERSION=0.11.2

RUN pip install --no-cache-dir "uv==$UV_VERSION"

WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project
COPY src ./src
RUN uv sync --frozen --no-dev

RUN useradd --create-home --uid 1000 saturday && mkdir /data && chown saturday /data
USER saturday

ENV PATH="/app/.venv/bin:$PATH" \
    SAT_DATA_DIR=/data \
    SAT_HOST=0.0.0.0 \
    SAT_PORT=8060 \
    SAT_ENV_FILE=/nonexistent \
    PYTHONUNBUFFERED=1

VOLUME /data
EXPOSE 8060
HEALTHCHECK --interval=60s --timeout=5s --start-period=20s \
  CMD python -c "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/healthz' % os.environ.get('SAT_PORT', '8060'), timeout=4)"
CMD ["sat", "serve"]
