"""Запросы к DeepSeek. Сюда приходит только текст с метками, ключ хранится в отдельном файле."""

import getpass
import json
import os
import sys
import time
import urllib.error
import urllib.request
from http.client import HTTPException
from pathlib import Path

LIMIT = 5 * 1024 * 1024
TIMEOUT = 600
PAUSE = 5
# Ключ слева хранится в базе и в браузере. Справа название на экране и имя модели в API.
MODELS = {
    "deepseek": ("DeepSeek Flash", "deepseek-flash"),
    "deepseek-pro": ("DeepSeek Pro", "deepseek-v4-pro"),
}


class ModelError(Exception):
    """Причина для владельца. Текст выписки сюда не попадает."""


def title(model):
    # В старых копиях базы встречаются модели, которых уже нет.
    return MODELS[model][0] if model in MODELS else model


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


def ask(prompt, schema, model):
    """Ответ по схеме и число токенов. Инструменты модели не передаются."""
    if not key():
        raise ModelError("Не указан ключ DeepSeek")
    body = dict(
        model=MODELS[model][1],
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
        except (OSError, HTTPException) as exc:
            # Обрыв повторяем. Истёкшее время — нет: ответ долгий и мог быть уже оплачен.
            late = isinstance(getattr(exc, "reason", exc), TimeoutError)
            if attempt < 2 and not late:
                time.sleep(PAUSE * (attempt + 1))
                continue
            raise ModelError("DeepSeek не отвечает") from None
        except ValueError:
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


if __name__ == "__main__":
    if sys.argv[1:] != ["key"]:
        sys.exit("Команда одна — python -m app.deepseek key")
    save_key()
