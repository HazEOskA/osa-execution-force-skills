FROM python:3.12-slim AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY pyproject.toml README.md ./
COPY app ./app
COPY registry ./registry
COPY skills ./skills
COPY policies ./policies
RUN pip install --no-cache-dir .
RUN python -m app.cli validate-registry
EXPOSE 8643
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8643"]
