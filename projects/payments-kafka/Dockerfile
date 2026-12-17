# The payments runtime in one container: relay, consumers, orders API, simulators and
# /metrics. `make demo` builds it; in the cloud each part can become its own container.
FROM public.ecr.aws/docker/library/python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7
COPY --from=ghcr.io/astral-sh/uv:0.13.9@sha256:d3b601f0c7b118bc1753febf7c41cc80981df678445e0254284eecf84db79a7d /uv /bin/uv

ENV UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1 UV_PYTHON_DOWNLOADS=never \
    PYTHONUNBUFFERED=1 PAYMENTS_BIND=0.0.0.0
WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --locked --no-dev --no-install-project
COPY src ./src
RUN uv sync --locked --no-dev && useradd --system --uid 10001 app \
 && mkdir -p /data/recordings && chown app /data/recordings
USER app

EXPOSE 8080 9464 12111
HEALTHCHECK --interval=5s --timeout=3s --retries=20 \
  CMD ["/app/.venv/bin/python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:9464/metrics', timeout=2)"]
CMD ["/app/.venv/bin/python", "-m", "payments.runtime"]
