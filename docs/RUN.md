# Запуск и обслуживание

Команды выполняются из корня проекта в Bash. Авторизации нет, порт открыт только на 127.0.0.1.

## Docker

```bash
docker compose up --build -d
docker compose ps
```

Приложение откроется на [127.0.0.1:8000](http://127.0.0.1:8000). База и ключ лежат в томе `ledger`, внутри контейнера это `/data`. `docker compose down` останавливает приложение и сохраняет том. Опция `-v` удаляет том вместе с данными, не используйте её.

## Ключ DeepSeek

Нужен ключ API с положительным балансом. Команда спросит его и сохранит рядом с базой, в файле с доступом только для приложения. В резервную копию базы ключ не попадает. Не пишите его в `.env` и `compose.yaml`.

```bash
docker compose exec dashboard python -m app.deepseek key
```

Модель выбирают на экранах «Импорт» и «Инсайты»: DeepSeek Flash по умолчанию или Pro, который дороже в несколько раз. Рассуждения включены на уровне `high`, без них модель путает переводы с покупками. Другой уровень задаёт `DEEPSEEK_EFFORT` (none, low, high, max) в файле `.env`.

## Обновление

Сначала сделайте копию базы, затем повторите `docker compose up --build -d`. Новая версия сама обновит схему при запуске, прежняя такую базу уже не откроет.

## Версии библиотек

Точные версии записаны в `requirements.txt` и `package-lock.json`, поэтому каждая сборка ставит одно и то же. Сами они не обновляются, в том числе ради исправлений безопасности. Первая команда обновляет библиотеки Python в пределах `requirements.in`, вторая — npm после правки версий в `package.json`. Затем нужны тесты из [AGENTS.md](../AGENTS.md).

```bash
uv pip compile requirements.in --universal --python-version 3.12 --annotation-style line --upgrade -o requirements.txt
docker run --rm --user "$(id -u):$(id -g)" -e HOME=/tmp -v "$PWD:/w" -w /w node:22-alpine npm install --package-lock-only
```

## Копия базы

Команда создаёт согласованный снимок работающей базы, проверяет его и никогда не заменяет существующий файл, поэтому каждый раз берите новое имя. Не копируйте рабочую базу напрямую через `docker compose cp`. Храните копии вне проекта и на другом диске.

```bash
N=$(date +%F-%H%M)
mkdir -p "$HOME/fin-backups"
docker compose exec dashboard python -m app.db /data/ledger.sqlite3 "/tmp/$N.sqlite3"
docker compose cp "dashboard:/tmp/$N.sqlite3" "$HOME/fin-backups/$N.sqlite3"
```

## Восстановление

Верните снимок в том под новым именем и откройте его на другом порту. Копии прежних версий обновятся при запуске.

```bash
docker compose cp "$HOME/fin-backups/ИМЯ.sqlite3" dashboard:/tmp/restore-input.sqlite3
docker compose exec --user root dashboard chown fin /tmp/restore-input.sqlite3
docker compose exec dashboard python -m app.db /tmp/restore-input.sqlite3 /data/restored.sqlite3
docker compose run --rm -p 127.0.0.1:8001:8000 -e FIN_DB=/data/restored.sqlite3 dashboard
```

На [порту 8001](http://127.0.0.1:8001) проверьте партии, итоги и несколько своих правок, затем нажмите Ctrl+C. Чтобы перейти на эту базу, задайте `FIN_DB=/data/restored.sqlite3` в файле `.env` рядом с `compose.yaml` и выполните `docker compose up -d --force-recreate`. Прежняя база останется в томе. В следующих копиях указывайте новый путь.

## Без Docker

Понадобятся Python 3.12+, Node.js 22.13+ и `pdftotext` из пакета poppler-utils.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
npm ci
npm run build
python -m app.deepseek key
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --no-access-log
```

База лежит в `data/ledger.sqlite3`, другой путь задаёт `FIN_DB`. Ключ хранится в `~/.config/finanalytics/deepseek.key`, другой путь задаёт `DEEPSEEK_KEY_FILE`. Копию делает та же команда `python -m app.db ОТКУДА КУДА`.

Команды тестов — в [AGENTS.md](../AGENTS.md).
