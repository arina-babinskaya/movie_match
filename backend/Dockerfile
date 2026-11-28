FROM python:3.13-slim AS api_base
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app/backend
COPY backend/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && useradd --create-home --uid 10001 moviematch
EXPOSE 8000
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]

FROM api_base AS api
COPY backend/app ./app
COPY backend/alembic ./alembic
COPY backend/alembic.ini .
USER moviematch

FROM api AS test
USER root
ENV ENVIRONMENT=development
COPY backend/requirements-dev.txt backend/requirements-data.txt ./
RUN pip install --no-cache-dir -r requirements-dev.txt -r requirements-data.txt
COPY backend/scripts ./scripts
COPY backend/tests ./tests
USER moviematch

FROM node:22-bookworm-slim AS web
WORKDIR /web
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM api_base AS semantic_dependencies
COPY backend/requirements-ml.txt .
RUN pip install --no-cache-dir torch==2.8.0 --index-url https://download.pytorch.org/whl/cpu \
    && pip install --no-cache-dir -r requirements-ml.txt

FROM semantic_dependencies AS semantic
COPY --from=api /app/backend /app/backend
COPY --from=web /web/dist /app/web
ENV STATIC_DIR=/app/web ENVIRONMENT=production
USER moviematch
