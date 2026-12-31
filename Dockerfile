FROM node:22-alpine AS ui
WORKDIR /build
COPY package.json package-lock.json tsconfig.json index.html ./
COPY web ./web
RUN npm ci --no-audit --no-fund && npm run build

FROM python:3.13-slim
WORKDIR /opt/fin
RUN apt-get update && apt-get install -y --no-install-recommends poppler-utils && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && useradd --system --uid 10001 fin && mkdir /data && chown fin /data
COPY app/*.py ./app/
COPY app/migrations/*.sql ./app/migrations/
COPY --from=ui /build/dist ./dist
ENV FIN_DB=/data/ledger.sqlite3 DEEPSEEK_KEY_FILE=/data/deepseek.key PYTHONDONTWRITEBYTECODE=1
USER fin
CMD ["uvicorn","app.main:app","--host","0.0.0.0","--port","8000","--no-access-log"]
