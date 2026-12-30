# Версия закреплена, параметры запуска в service.py проверены на ней.
FROM node:22-alpine AS codex
RUN npm install -g --no-audit --no-fund @openai/codex@0.180.0 \
    && cp "$(find /usr/local/lib/node_modules/@openai -path '*/vendor/*/bin/codex' -type f)" /codex

FROM python:3.13-slim
WORKDIR /opt/codex
# Номер пользователя тот же, что у приложения. Том со входом уже принадлежит ему.
RUN useradd --system --uid 10001 fin && mkdir /codex && chown fin /codex && chmod 700 /codex
COPY --from=codex /codex /usr/local/bin/codex
COPY service.py .
ENV CODEX_HOME=/codex DEEPSEEK_KEY_FILE=/codex/deepseek.key HOME=/tmp PYTHONDONTWRITEBYTECODE=1
USER fin
CMD ["python","service.py","0.0.0.0"]
