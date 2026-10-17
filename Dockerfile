# Mbora (repo: cv-coach): one container for the WhatsApp webhook, website chat and /stats.
FROM python:3.13-slim

# Pango + HarfBuzz for WeasyPrint (PDF CVs); Liberation Sans is the CV font.
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
       libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz-subset0 fonts-liberation \
    && rm -rf /var/lib/apt/lists/*

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    DB_PATH=/data/state.db

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY . .

# Run as a non-root user. /data holds the SQLite database: mount a
# persistent volume there, or every redeploy starts with an empty database.
RUN useradd --create-home --uid 1000 app \
    && mkdir -p /data \
    && chown app:app /data
USER app
VOLUME ["/data"]

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=4)"

# One worker: rate limits and PDF links live in memory, and SQLite wants a
# single writer. --forwarded-allow-ips trusts the reverse proxy (Coolify's
# Traefik) so rate limits see the real client IP; the container port must
# only be reachable through that proxy.
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", \
     "--proxy-headers", "--forwarded-allow-ips", "*"]
