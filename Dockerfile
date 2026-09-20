FROM python:3.12-slim AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1

# Pull Debian security fixes present after the mutable slim base-image digest.
# Trivy CI is fail-closed on HIGH/CRITICAL findings, so keep OS packages current
# instead of suppressing fixed CVEs with an ignore file.
RUN apt-get update \
    && apt-get upgrade -y --no-install-recommends \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
RUN apt-get update \
    && apt-get upgrade -y \
    && rm -rf /var/lib/apt/lists/*
COPY pyproject.toml README.md ./
COPY app ./app
COPY alembic.ini ./alembic.ini
COPY migrations ./migrations
COPY registry ./registry
COPY skills ./skills
COPY policies ./policies
RUN pip install --no-cache-dir .
RUN python -m app.cli validate-registry
EXPOSE 8643
HEALTHCHECK --interval=10s --timeout=3s --start-period=10s --retries=5 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8643/health', timeout=2)"
CMD ["python", "-m", "app.start"]
