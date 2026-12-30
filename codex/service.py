"""Сервис внешних моделей. Принимает текст с метками и схему ответа, возвращает JSON.

Модели две, Codex CLI и DeepSeek API. Вход и ключ хранятся только здесь. Работает отдельно от приложения. Базы, PDF и таблицы подмен здесь нет.
"""

import getpass
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from http.client import HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

LIMIT = 5 * 1024 * 1024
TIMEOUT = 600
PAUSE = 5
# Команды, браузер и плагины модели не нужны. Текст выписки — недоверенные данные.
OFF = (
    "shell_tool unified_exec apps plugins browser_use computer_use image_generation "
    "code_mode_host multi_agent goals hooks"
).split()


class ModelError(Exception):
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
        raise ModelError("Codex не установлен") from None
    except subprocess.TimeoutExpired:
        raise ModelError("Codex не ответил вовремя") from None


def ready():
    try:
        return run(["login", "status"], None, "", 20).returncode == 0
    except ModelError:
        return False


def codex(prompt, schema):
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
        failure, tokens = "", [0, 0]
        for line in done.stdout.splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            kind = event.get("type", "")
            item = event.get("item", {}).get("type", "")
            if kind == "turn.completed":
                used = event.get("usage") or {}
                tokens = [used.get("input_tokens", 0), used.get("output_tokens", 0)]
            if kind in ("turn.failed", "error"):
                failure = str(event.get("error", event).get("message", ""))[:300]
            elif kind.startswith("item.") and item not in ("agent_message", "reasoning", "error"):
                raise ModelError("Codex попытался использовать инструмент. Ответ отклонён")
        if done.returncode or failure:
            raise ModelError(
                "Codex завершился с ошибкой. " + (failure or "Проверьте вход и лимиты подписки")
            )
        try:
            return json.loads((root / "answer.json").read_text(encoding="utf8")), tokens
        except (OSError, ValueError):
            raise ModelError("Codex вернул неполный ответ") from None


def key_file():
    return Path(os.getenv("DEEPSEEK_KEY_FILE") or Path.home() / ".config/finanalytics/deepseek.key")


def key():
    try:
        return key_file().read_text().strip()
    except OSError:
        return ""


def save_key():
    """Ключ вводится в терминале владельца и не попадает в настройки Docker и журналы."""
    value = getpass.getpass("Ключ DeepSeek API (ввод не отображается): ").strip()
    if not value.isascii() or value.split() != [value]:
        sys.exit("Это не похоже на ключ. Ничего не изменено")
    key_file().parent.mkdir(parents=True, exist_ok=True)
    with open(os.open(key_file(), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as file:
        file.write(value)
    print("Ключ сохранён")


def deepseek(prompt, schema):
    if not key():
        raise ModelError("Не указан ключ DeepSeek")
    body = dict(
        model=os.getenv("DEEPSEEK_MODEL") or "deepseek-flash",
        input=prompt,
        reasoning={"effort": os.getenv("DEEPSEEK_EFFORT") or "high"},
        max_output_tokens=128000,
        temperature=0,
        text={"format": {"type": "json_schema", "name": "answer", "schema": schema}},
    )
    request = urllib.request.Request(
        os.getenv("DEEPSEEK_URL") or "https://api.deepseek.com/responses",
        json.dumps(body).encode(),
        {"Content-Type": "application/json", "Authorization": "Bearer " + key()},
    )
    # Текст ошибки 401 повторяет ключ, поэтому известные причины называем сами.
    reasons = {
        401: "DeepSeek не принял ключ. Введите его ещё раз",
        402: "На балансе DeepSeek закончились деньги",
        429: "DeepSeek ограничил частоту запросов. Попробуйте позже",
    }
    for attempt in range(3):
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
                reply = json.loads(response.read(LIMIT))
            break
        except urllib.error.HTTPError as exc:
            exc.close()
            if attempt < 2 and exc.code in (429, 500, 503):
                time.sleep(PAUSE * (attempt + 1))
                continue
            reason = reasons.get(exc.code, f"DeepSeek вернул ошибку {exc.code}")
            raise ModelError(reason) from None
        except (OSError, HTTPException, ValueError):
            raise ModelError("DeepSeek не отвечает") from None
    used = reply.get("usage") or {}
    text = "".join(
        part.get("text", "")
        for item in reply.get("output") or []
        if item.get("type") == "message"
        for part in item.get("content") or []
        if part.get("type") == "output_text"
    )
    try:
        if reply.get("status") != "completed":
            raise ValueError
        return json.loads(text), [used.get("input_tokens", 0), used.get("output_tokens", 0)]
    except ValueError:
        raise ModelError("DeepSeek вернул неполный ответ") from None


MODELS = {"codex": codex, "deepseek": deepseek}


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
            self.reply(200, {"codex": ready(), "deepseek": bool(key())})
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
            prompt, schema, model = body["prompt"], body["schema"], MODELS[body["model"]]
        except (ValueError, KeyError, TypeError):
            return self.reply(400, {"error": "Запрос отклонён"})
        try:
            answer, tokens = model(prompt, schema)
            self.reply(200, {"answer": answer, "tokens": tokens})
        except ModelError as exc:
            self.reply(502, {"error": str(exc)})

    def log_message(self, *args):
        pass


def server(host="127.0.0.1", port=8010):
    return ThreadingHTTPServer((host, port), Handler)


if __name__ == "__main__":
    if sys.argv[1:] == ["key"]:
        save_key()
    else:
        server(*sys.argv[1:2]).serve_forever()
