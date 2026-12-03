"""Backend голосования книжного клуба: FastAPI + PostgreSQL."""
import os, time
from contextlib import asynccontextmanager
from uuid import UUID, uuid4
from fastapi import FastAPI, Header, HTTPException, Response
from psycopg_pool import AsyncConnectionPool, PoolTimeout
import psycopg
from psycopg.types.json import Jsonb

DSN = os.environ.get("DSN", "")
POOL = int(os.environ.get("POOL", "10"))
pool = AsyncConnectionPool(DSN, min_size=POOL, max_size=POOL, open=False, timeout=2.0,
    check=AsyncConnectionPool.check_connection)  # проверка соединения при выдаче: после сбоя БД не отдаём «мёртвые» соединения  # ждём соединение не дольше 2 с

@asynccontextmanager
async def lifespan(app):
    await pool.open(wait=True)
    try:
        yield
    finally:
        await pool.close()

app = FastAPI(lifespan=lifespan)

def hdr(resp, t0, db_ms): 
    resp.headers["X-App-Ms"] = f"{(time.perf_counter()-t0)*1000:.1f}"; resp.headers["X-DB-Ms"] = f"{db_ms:.1f}"

def unavailable():
    return HTTPException(503, "Сервис временно недоступен, голос не сохранён")

@app.get("/health")
async def health():
    try:
        async with pool.connection() as conn:
            await conn.execute("SELECT 1")
    except (PoolTimeout, psycopg.OperationalError):
        raise unavailable()
    return {"status": "ok"}

@app.get("/polls/{poll_id}")
async def open_poll(poll_id: int, response: Response, x_user_id: int = Header()):
    """Шаги 1-2: открыть страницу голосования (2 чтения БД): варианты+счётчики, членство и свой голос."""
    t0 = time.perf_counter(); db = 0.0
    try:
        async with pool.connection() as conn:
            d0 = time.perf_counter()
            cur = await conn.execute("""SELECT p.title, p.closes_at, p.club_id, o.id, o.book,
                       (SELECT count(*) FROM votes v WHERE v.poll_id=p.id AND v.option_id=o.id)
                       FROM polls p JOIN options o ON o.poll_id=p.id WHERE p.id=%s ORDER BY o.id""", (poll_id,))
            rows = await cur.fetchall()
            if not rows: raise HTTPException(404, "нет такого голосования")
            cur = await conn.execute("""SELECT (SELECT option_id FROM votes WHERE poll_id=%s AND user_id=%s),
                       EXISTS(SELECT 1 FROM memberships WHERE club_id=%s AND user_id=%s)""", (poll_id, x_user_id, rows[0][2], x_user_id))
            mine, member = await cur.fetchone()
            db = (time.perf_counter()-d0)*1000
    except (PoolTimeout, psycopg.OperationalError): raise unavailable()
    if not member: raise HTTPException(403, "не участник клуба")
    hdr(response, t0, db)
    return {"title": rows[0][0], "closes_at": rows[0][1].isoformat(), "my_vote": mine,
            "options": [{"id": r[3], "book": r[4], "votes": r[5]} for r in rows]}

@app.post("/polls/{poll_id}/vote/{option_id}")
async def vote(poll_id: int, option_id: int, response: Response, x_user_id: int = Header()):
    """Шаги 3-5: одна транзакция. Повтор безопасен (идемпотентно): уникальность (poll_id, user_id)."""
    t0 = time.perf_counter(); db = 0.0
    try:
        async with pool.connection() as conn:
            d0 = time.perf_counter()
            async with conn.transaction():
                cur = await conn.execute("SELECT club_id, closes_at > now() FROM polls WHERE id=%s", (poll_id,))
                p = await cur.fetchone()
                if not p: raise HTTPException(404, "нет такого голосования")
                if not p[1]: raise HTTPException(409, "голосование закрыто")
                cur = await conn.execute("SELECT 1 FROM memberships WHERE club_id=%s AND user_id=%s", (p[0], x_user_id))
                if not await cur.fetchone(): raise HTTPException(403, "не участник клуба")
                cur = await conn.execute("""INSERT INTO votes(poll_id,user_id,option_id)
                    SELECT %s,%s,o.id FROM options o WHERE o.id=%s AND o.poll_id=%s
                    ON CONFLICT (poll_id,user_id) DO NOTHING RETURNING option_id""", (poll_id, x_user_id, option_id, poll_id))
                ins = await cur.fetchone()
                if ins: status, opt = "accepted", ins[0]
                else:
                    cur = await conn.execute("SELECT option_id FROM votes WHERE poll_id=%s AND user_id=%s", (poll_id, x_user_id))
                    row = await cur.fetchone()
                    if not row: raise HTTPException(400, "нет такого варианта")
                    status, opt = "already", row[0]       # повтор: возвращаем ранее принятый голос, дубля нет
            db = (time.perf_counter()-d0)*1000
    except (PoolTimeout, psycopg.OperationalError): raise unavailable()
    hdr(response, t0, db)
    return {"status": status, "option_id": opt}

@app.get("/polls/{poll_id}/results")
async def results(poll_id: int, response: Response, x_user_id: int = Header()):
    """Шаг 6: опрос результатов (1 чтение БД)."""
    t0 = time.perf_counter()
    try:
        async with pool.connection() as conn:
            d0 = time.perf_counter()
            cur = await conn.execute("SELECT option_id, count(*) FROM votes WHERE poll_id=%s GROUP BY option_id ORDER BY option_id", (poll_id,))
            rows = await cur.fetchall(); db = (time.perf_counter()-d0)*1000
    except (PoolTimeout, psycopg.OperationalError): raise unavailable()
    hdr(response, t0, db)
    return {"counts": {r[0]: r[1] for r in rows}}


@app.post("/polls/{poll_id}/reports", status_code=202)
async def create_report(poll_id: int, x_user_id: int = Header()):
    """Save a consistent snapshot and its queued job in the same transaction."""
    job_id = uuid4()
    try:
        async with pool.connection() as conn:
            cur = await conn.execute("""SELECT p.title,
                EXISTS(SELECT 1 FROM memberships m WHERE m.club_id=p.club_id AND m.user_id=%s),
                COALESCE((SELECT jsonb_agg(jsonb_build_object('id',o.id,'book',o.book,'votes',
                    (SELECT count(*) FROM votes v WHERE v.poll_id=p.id AND v.option_id=o.id)) ORDER BY o.id)
                    FROM options o WHERE o.poll_id=p.id), '[]'::jsonb), statement_timestamp()
                FROM polls p WHERE p.id=%s""", (x_user_id, poll_id))
            row = await cur.fetchone()
            if not row:
                raise HTTPException(404, "нет такого голосования")
            title, member, options, snapshot_at = row
            if not member:
                raise HTTPException(403, "не участник клуба")
            payload = {"poll_id": poll_id, "title": title, "options": options,
                       "snapshot_at": snapshot_at.isoformat()}
            await conn.execute("INSERT INTO report_jobs(id,poll_id,requested_by,payload) VALUES (%s,%s,%s,%s)",
                               (job_id, poll_id, x_user_id, Jsonb(payload)))
    except (PoolTimeout, psycopg.OperationalError):
        raise HTTPException(503, "Сервис заданий временно недоступен")
    return {"job_id": str(job_id), "status": "queued",
            "status_url": f"/polls/{poll_id}/reports/{job_id}"}


@app.get("/polls/{poll_id}/reports/{job_id}")
async def report_status(poll_id: int, job_id: UUID, x_user_id: int = Header()):
    try:
        async with pool.connection() as conn:
            cur = await conn.execute("""SELECT j.requested_by,
                EXISTS(SELECT 1 FROM memberships m WHERE m.club_id=p.club_id AND m.user_id=%s),
                j.status,j.attempt,j.process_count,j.created_at,j.finished_at,j.error,j.result
                FROM report_jobs j JOIN polls p ON p.id=j.poll_id
                WHERE j.id=%s AND j.poll_id=%s""", (x_user_id, job_id, poll_id))
            row = await cur.fetchone()
    except (PoolTimeout, psycopg.OperationalError):
        raise HTTPException(503, "Сервис заданий временно недоступен")
    if not row:
        raise HTTPException(404, "нет такого задания")
    if row[0] != x_user_id or not row[1]:
        raise HTTPException(403, "нет доступа к заданию")
    return dict(zip(("job_id", "status", "attempt", "process_count", "created_at", "finished_at", "error", "result"),
                    (str(job_id), *row[2:])))

