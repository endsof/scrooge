from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import Field
from starlette.concurrency import run_in_threadpool
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import aliases, db, deepseek, extract, importer, insights, ledger, trips
from .contract import Model, Positive
from .report import Filters, dashboard


@asynccontextmanager
async def lifespan(app):
    db.migrate()
    extract.interrupted()
    insights.interrupted()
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


MONEY = set(
    """amount net delta credits debits gross_purchases refunds net_expenses per_day median_purchase
    average_purchase by_hint unresolved_outgoing
    gross cells total was now change before during after""".split()
)


# Копейки передаём строками, чтобы браузер не терял точность.
def wire(data, money=False):
    if isinstance(data, list):
        return [wire(item, money) for item in data]
    if isinstance(data, dict):
        return {k: wire(v, k in MONEY or k.endswith("_minor")) for k, v in data.items()}
    return str(data) if money and type(data) is int else data


@app.post("/api/preview")
def preview(upload: importer.Upload):
    with db.session() as conn:
        return wire(importer.process(conn, upload))


class Confirm(importer.Upload):
    # Разобранные PDF, из которых собрана партия.
    source: extract.Choice | None = None


@app.post("/api/confirm")
def confirm(upload: Confirm):
    # Партия, связь счетов и очередь выписок записываются вместе или не записываются совсем.
    with db.session(True) as conn:
        result = importer.process(conn, upload, True)
        if upload.source:
            extract.finish(conn, upload.source)
        return wire(result)


@app.post("/api/report")
def report(filters: Filters):
    with db.session() as conn:
        return wire(dashboard(conn, filters))


@app.post("/api/edit")
def edit(change: ledger.Edit):
    with db.session(True) as conn:
        ledger.edit(conn, change)


@app.post("/api/pair/{tx}/{other}")
def pair(tx: int, other: int):
    with db.session(True) as conn:
        ledger.pair(conn, tx, other)


@app.post("/api/trip/save")
def trip_save(trip: trips.Trip):
    with db.session(True) as conn:
        return {"id": trips.save(conn, trip)}


@app.post("/api/trip/delete/{trip}")
def trip_delete(trip: int):
    with db.session(True) as conn:
        trips.delete(conn, trip)


@app.post("/api/trip/mark")
def trip_mark(change: trips.Mark):
    with db.session(True) as conn:
        trips.mark(conn, change)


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
async def extract_upload(request: Request, name: str = "", model: str = "deepseek"):
    if model not in deepseek.MODELS:
        raise ValueError("Неизвестная модель")
    data = bytearray()
    async for part in request.stream():
        data += part
        if len(data) > extract.LIMIT:
            raise ValueError("Файл больше 20 МБ")
    if not deepseek.key():
        raise ValueError("DeepSeek не подключён")
    return {"id": await run_in_threadpool(extract.start, bytes(data), name, model)}


@app.post("/api/extract/state")
def extract_state():
    with db.session() as conn:
        state = extract.overview(conn)
    return state | {"connected": bool(deepseek.key())}


@app.post("/api/extract/build")
def extract_build(choice: extract.Choice):
    with db.session() as conn:
        return extract.build(conn, choice)


@app.post("/api/extract/remove/{job}")
def extract_remove(job: int):
    with db.session(True) as conn:
        extract.remove(conn, job)


@app.post("/api/insights/state")
def insights_state(filters: Filters):
    with db.session() as conn:
        state = insights.view(conn, filters)
    return wire(state) | {"connected": bool(deepseek.key())}


@app.post("/api/insights/start")
def insights_start(body: insights.Start):
    if not deepseek.key():
        raise ValueError("DeepSeek не подключён")
    return {"id": insights.start(body)}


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
