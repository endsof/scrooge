"""Сервис вокруг Codex CLI. Принимает текст с метками и схему ответа, возвращает JSON.

Работает отдельно от приложения. Базы, PDF и таблицы подмен здесь нет.
"""

import json
import os
import subprocess
import sys
import tempfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

LIMIT = 5 * 1024 * 1024
TIMEOUT = 600
# Команды, браузер и плагины модели не нужны. Текст выписки — недоверенные данные.
OFF = (
    "shell_tool unified_exec apps plugins browser_use computer_use image_generation "
    "code_mode_host multi_agent goals hooks"
).split()


class CodexError(Exception):
    """Причина для владельца. Текст выписки сюда не попадает."""


def run(args, folder, text, timeout):
    env = {k: os.environ[k] for k in ("PATH", "HOME", "CODEX_HOME") if k in os.environ}
    try:
        return subprocess.run(
            [os.getenv("CODEX_BIN", "codex"), *args],
            input=text,
            capture_output=True,
            encoding="utf8",
            cwd=folder,
            env=env,
            timeout=timeout,
        )
    except FileNotFoundError:
        raise CodexError("Codex не установлен") from None
    except subprocess.TimeoutExpired:
        raise CodexError("Codex не ответил вовремя") from None


def ready():
    try:
        return run(["login", "status"], None, "", 20).returncode == 0
    except CodexError:
        return False


def ask(prompt, schema):
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        (root / "empty").mkdir()
        (root / "schema.json").write_text(json.dumps(schema))
        args = ["exec", "--ephemeral", "--skip-git-repo-check", "--ignore-user-config"]
        args += ["--ignore-rules", "--no-read-memories", "--no-subagents", "--json"]
        args += ["--web-search", "disabled", "--sandbox", "read-only", "--color", "never"]
        args += ["--effort", os.getenv("CODEX_EFFORT", "low")]
        if model := os.getenv("CODEX_MODEL"):
            args += ["--model", model]
        for feature in OFF:
            args += ["--disable", feature]
        args += ["--cd", str(root / "empty"), "--output-schema", str(root / "schema.json")]
        args += ["--output-last-message", str(root / "answer.json"), "-"]
        done = run(args, folder, prompt, TIMEOUT)
        failure = ""
        for line in done.stdout.splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            kind = event.get("type", "")
            item = event.get("item", {}).get("type", "")
            if kind in ("turn.failed", "error"):
                failure = str(event.get("error", event).get("message", ""))[:300]
            elif kind.startswith("item.") and item not in ("agent_message", "reasoning", "error"):
                raise CodexError("Codex попытался использовать инструмент. Ответ отклонён")
        if done.returncode or failure:
            raise CodexError(
                "Codex завершился с ошибкой. " + (failure or "Проверьте вход и лимиты подписки")
            )
        try:
            return json.loads((root / "answer.json").read_text(encoding="utf8"))
        except (OSError, ValueError):
            raise CodexError("Codex вернул неполный ответ") from None


class Handler(BaseHTTPRequestHandler):
    def reply(self, status, body):
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == "/status":
            self.reply(200, {"ready": ready()})
        else:
            self.reply(404, {"error": "Не найдено"})

    def do_POST(self):
        size = self.headers.get("Content-Length", "")
        size = int(size) if size.isdecimal() else 0
        # Заголовок не даёт странице в браузере отправить сюда запрос без разрешения.
        if self.path != "/ask" or self.headers.get("X-Fin") != "1" or not 0 < size <= LIMIT:
            return self.reply(400, {"error": "Запрос отклонён"})
        try:
            body = json.loads(self.rfile.read(size))
            prompt, schema = body["prompt"], body["schema"]
        except (ValueError, KeyError, TypeError):
            return self.reply(400, {"error": "Запрос отклонён"})
        try:
            self.reply(200, {"answer": ask(prompt, schema)})
        except CodexError as exc:
            self.reply(502, {"error": str(exc)})

    def log_message(self, *args):
        pass


def server(host="127.0.0.1", port=8010):
    return ThreadingHTTPServer((host, port), Handler)


if __name__ == "__main__":
    server(*sys.argv[1:2]).serve_forever()
