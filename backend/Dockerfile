FROM python:3.13-slim AS api
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app/backend
COPY backend/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && useradd --create-home --uid 10001 moviematch
COPY backend/app ./app
COPY backend/alembic ./alembic
COPY backend/alembic.ini .
USER moviematch
EXPOSE 8000
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]

FROM api AS development
USER root
COPY backend/requirements-dev.txt .
RUN pip install --no-cache-dir -r requirements-dev.txt
USER moviematch

FROM development AS test
USER root
COPY backend/requirements-data.txt .
RUN pip install --no-cache-dir -r requirements-data.txt
COPY backend/scripts ./scripts
COPY backend/tests ./tests
USER moviematch

FROM node:22-bookworm-slim AS web
WORKDIR /web
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM api AS production
COPY --from=web /web/dist /app/web
ENV STATIC_DIR=/app/web ENVIRONMENT=production
