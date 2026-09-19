FROM python:3.12-slim AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
# Pakiety systemowe dziedziczone z obrazu bazowego niosą naprawialne podatności HIGH,
# które bramka skanu obrazu odrzuca. Nakładamy dostępne poprawki bezpieczeństwa na
# etapie budowania zamiast przypinać digest bazy, który i tak by się zestarzał.
RUN apt-get update \
 && DEBIAN_FRONTEND=noninteractive apt-get upgrade -y \
 && apt-get clean \
 && rm -rf /var/lib/apt/lists/*
WORKDIR /app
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
