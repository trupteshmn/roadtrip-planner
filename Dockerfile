FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8080

WORKDIR /app

# Install uv for fast, reproducible dependency installs
COPY --from=ghcr.io/astral-sh/uv:0.6.14 /uv /uvx /usr/local/bin/

# Copy project metadata first for better layer caching
COPY pyproject.toml README.md ./
COPY roadtrip_planner ./roadtrip_planner
COPY server.py ./
COPY evals ./evals

RUN uv pip install --system --no-cache .

# Run as non-root user for Cloud Run security best practices
RUN useradd --create-home --shell /bin/bash appuser && \
    chown -R appuser:appuser /app
USER appuser

EXPOSE 8080

CMD ["uvicorn", "server:app", "--host", "0.0.0.0", "--port", "8080"]
