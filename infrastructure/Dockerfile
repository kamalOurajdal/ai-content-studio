FROM node:24-bookworm-slim AS web
WORKDIR /build
COPY apps/dashboard/package*.json ./
RUN npm ci --no-audit --no-fund
COPY apps/dashboard/ ./
RUN npm run build

FROM node:24-bookworm-slim AS renderer
WORKDIR /renderer
COPY apps/video-renderer/package*.json ./
RUN npm ci --no-audit --no-fund

FROM python:3.12-slim-bookworm
ENV PYTHONUNBUFFERED=1 STUDIO_DATA=/data CHROME_BIN=/usr/bin/chromium DASHBOARD_DIR=/app/apps/dashboard/dist/browser
WORKDIR /app
RUN sed -i 's|http://deb.debian.org|https://deb.debian.org|g' /etc/apt/sources.list.d/debian.sources && apt-get -o Acquire::Retries=2 update && apt-get install -y --no-install-recommends chromium ffmpeg libflite1 fonts-dejavu-core ca-certificates tini && rm -rf /var/lib/apt/lists/*
COPY --from=renderer /usr/local/bin/node /usr/local/bin/node
COPY requirements.lock .
RUN pip install --no-cache-dir -r requirements.lock
COPY studio studio
COPY scripts scripts
COPY migrations migrations
COPY config config
COPY alembic.ini .
COPY apps/video-renderer apps/video-renderer
COPY --from=renderer /renderer/node_modules apps/video-renderer/node_modules
COPY --from=web /build/dist/browser apps/dashboard/dist/browser
RUN useradd --create-home --uid 10001 studio && mkdir -p /data && chown -R studio:studio /data /app/apps/video-renderer
USER studio
ENTRYPOINT ["/usr/bin/tini","--"]
CMD ["uvicorn","studio.api:app","--host","0.0.0.0","--port","8000","--no-access-log"]
