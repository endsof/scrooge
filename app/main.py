from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import Field
from starlette.concurrency import run_in_threadpool
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import aliases, db, extract, importer, ledger
from .contract import Model, Positive


@asynccontextmanager
async def lifespan(app):
    db.migrate()
    extract.interrupted()
    yield


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "testserver"])


@app.middleware("http")
async def local(request: Request, call_next):
    if request.method != "GET" and request.headers.get("x-fin") != "1":
        return JSONResponse({"detail": "Запрос отклонён"}, 403)
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'"
    )
    return response


@app.exception_handler(RequestValidationError)
async def invalid(request, exc):
    return JSONResponse({"detail": "Проверьте поля и формат запроса"}, 422)


@app.exception_handler(ValueError)
async def error(request, exc):
    return JSONResponse({"detail": str(exc)}, 400)


# Копейки передаём строками, чтобы браузер не терял точность.
def wire(data):
    if isinstance(data, list):
        return [wire(item) for item in data]
    if isinstance(data, dict):
        result = {}
        for k, v in data.items():
            if k in ("categories", "daily") and isinstance(v, dict):
                result[k] = {key: str(amount) for key, amount in v.items()}
            elif type(v) is int and (
                k.endswith("_minor")
                or k
                in {
                    "amount",
                    "net",
                    "delta",
                    "credits",
                    "debits",
                    "gross_purchases",
                    "refunds",
                    "net_expenses",
                    "per_day",
                    "median_purchase",
                    "salary",
                    "loan_payments",
                    "by_hint",
                    "unresolved_outgoing",
                }
            ):
                result[k] = str(v)
            else:
                result[k] = wire(v)
        return result
    return data


@app.post("/api/preview")
def preview(upload: importer.Upload):
    with db.session() as conn:
        return wire(importer.process(conn, upload))


@app.post("/api/confirm")
def confirm(upload: importer.Upload):
    with db.session(True) as conn:
        return wire(importer.process(conn, upload, True))


@app.post("/api/report")
def report(filters: ledger.Filters):
    with db.session() as conn:
        return wire(ledger.dashboard(conn, filters))


@app.post("/api/edit")
def edit(change: ledger.Edit):
    with db.session(True) as conn:
        ledger.edit(conn, change)


@app.post("/api/pair/{tx}/{other}")
def pair(tx: int, other: int):
    with db.session(True) as conn:
        ledger.pair(conn, tx, other)


class Pairs(Model):
    pairs: list[Annotated[list[Positive], Field(min_length=2, max_length=2)]]


@app.post("/api/pairs")
def pairs(body: Pairs):
    with db.session(True) as conn:
        ledger.pair_all(conn, body.pairs)


@app.post("/api/rule/preview")
def rule_preview(rule: ledger.Rule):
    with db.session() as conn:
        return wire(ledger.plan(conn, rule))


@app.post("/api/rule/save")
def rule_save(rule: ledger.Rule):
    with db.session(True) as conn:
        ledger.save_rule(conn, rule)


@app.post("/api/extract/upload")
async def extract_upload(request: Request, name: str = "", model: str = "codex"):
    if model not in extract.MODELS:
        raise ValueError("Неизвестная модель")
    data = bytearray()
    async for part in request.stream():
        data += part
        if len(data) > extract.LIMIT:
            raise ValueError("Файл больше 20 МБ")
    if not (await run_in_threadpool(extract.connected))[model]:
        raise ValueError(f"{extract.MODELS[model]} не подключён")
    return {"id": await run_in_threadpool(extract.start, bytes(data), name, model)}


@app.post("/api/extract/state")
def extract_state():
    with db.session() as conn:
        state = extract.overview(conn)
    return state | {"connected": extract.connected()}


@app.post("/api/extract/build")
def extract_build(choice: extract.Choice):
    with db.session() as conn:
        return extract.build(conn, choice)


@app.post("/api/extract/finish")
def extract_finish(choice: extract.Choice):
    with db.session(True) as conn:
        extract.finish(conn, choice)


@app.post("/api/extract/remove/{job}")
def extract_remove(job: int):
    with db.session(True) as conn:
        extract.remove(conn, job)


class Own(Model):
    name: str
    own: bool


@app.post("/api/alias/own")
def alias_own(body: Own):
    with db.session(True) as conn:
        if body.name not in aliases.load(conn):
            raise ValueError("Подмена не найдена")
        aliases.mark(conn, body.name, body.own)


@app.post("/api/{action}/{number}")
def change(action: str, number: int):
    actions = {"rollback": importer.rollback, "undo": ledger.undo, "unpair": ledger.unpair}
    if action not in actions:
        raise ValueError("Неизвестное действие")
    with db.session(True) as conn:
        actions[action](conn, number)


app.mount("/", StaticFiles(directory="dist", html=True, check_dir=False))
