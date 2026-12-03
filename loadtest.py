import asyncio, aiohttp, random, time, json, sys, subprocess, os
from pathlib import Path
ROOT = Path(__file__).resolve().parent
BASE = os.environ.get("BASE_URL", "http://127.0.0.1:8080")

def db_rows(query):
    output = subprocess.run(
        ["docker", "compose", "exec", "-T", "storage", "sh", "-c",
         'exec psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Atc "$1"', "sh", query],
        cwd=ROOT, check=True, capture_output=True, text=True).stdout
    return [tuple(map(int, row.split("|"))) for row in output.splitlines()]
# пары (голосование, участник): участники клуба, 12 голосований на клуб
PAIRS = [(p, (((p-1)//12)*12) + k + 1) for p in range(1, 961) for k in range(12)]
random.seed(7); random.shuffle(PAIRS)
ptr = 0
def next_pair():
    global ptr; v = PAIRS[ptr]; ptr += 1; return v

def pct(a, q):
    if not a: return None
    a = sorted(a); return a[min(len(a)-1, int(q*len(a)))]

class Rec:
    def __init__(s): s.vote=[]; s.open=[]; s.poll=[]; s.codes={}; s.accepted={}; s.rejected=[]; s.vdb=[]; s.dup_sent=0; s.dup_ok=0; s.slow_fail=0
    def code(s,c): s.codes[c]=s.codes.get(c,0)+1

async def page(sess, rec, stop, pid, uid, off):
    await asyncio.sleep(off)
    while not stop.is_set():
        t=time.perf_counter()
        try:
            async with sess.get(f"{BASE}/polls/{pid}/results", headers={"X-User-Id":str(uid)}) as r:
                await r.read(); rec.poll.append((time.perf_counter()-t)*1000); rec.code(("poll", r.status))
        except Exception as e: rec.code(("poll","exc"))
        try: await asyncio.wait_for(stop.wait(), 10)
        except asyncio.TimeoutError: pass

async def one_vote(sess, rec, with_dup=True):
    pid, uid = next_pair(); opt = (pid-1)*4 + random.randint(1,4)
    h = {"X-User-Id": str(uid)}
    t=time.perf_counter()
    try:
        async with sess.get(f"{BASE}/polls/{pid}", headers=h) as r: await r.read(); rec.code(("open", r.status)); rec.open.append((time.perf_counter()-t)*1000)
    except Exception: rec.code(("open","exc"))
    async def post():
        t=time.perf_counter()
        try:
            async with sess.post(f"{BASE}/polls/{pid}/vote/{opt}", headers=h, timeout=aiohttp.ClientTimeout(total=10)) as r:
                body = await r.json(); ms=(time.perf_counter()-t)*1000
                return r.status, body, ms, r.headers.get("X-DB-Ms")
        except Exception as e: return "exc", None, (time.perf_counter()-t)*1000, None
    s, b, ms, dbms = await post()
    rec.vote.append(ms); rec.code(("vote", s))
    if dbms: rec.vdb.append(float(dbms))
    if s == 200: rec.accepted[(pid,uid)] = b["option_id"]
    else: rec.rejected.append((pid,uid,opt,s,ms))
    if with_dup and s == 200 and random.random() < 0.10:
        rec.dup_sent += 1
        s2, b2, _, _ = await post(); rec.code(("vote_dup", s2))
        if s2 == 200 and b2["option_id"] == b["option_id"]: rec.dup_ok += 1

async def run_phase(rate, secs, pages=240, with_dup=True, mid_hook=None):
    rec = Rec(); stop = asyncio.Event()
    conn = aiohttp.TCPConnector(limit=0)
    async with aiohttp.ClientSession(connector=conn) as sess:
        pt = [asyncio.create_task(page(sess, rec, stop, random.randint(1,960), random.randint(1,960), random.random()*10)) for _ in range(pages)]
        t0 = time.perf_counter(); tasks = []
        hook = asyncio.create_task(mid_hook(rec)) if mid_hook else None
        while time.perf_counter()-t0 < secs:
            tasks.append(asyncio.create_task(one_vote(sess, rec, with_dup)))
            await asyncio.sleep(random.expovariate(rate))
        await asyncio.gather(*tasks, return_exceptions=True); stop.set()
        if hook: await hook
        await asyncio.gather(*pt, return_exceptions=True)
    return rec

def summarize(rec):
    return {"vote_p50": pct(rec.vote,.5), "vote_p95": pct(rec.vote,.95), "vote_max": max(rec.vote) if rec.vote else None,
            "open_p50": pct(rec.open,.5), "open_p95": pct(rec.open,.95),
            "poll_p50": pct(rec.poll,.5), "poll_p95": pct(rec.poll,.95),
            "vote_db_p50": pct(rec.vdb,.5), "vote_db_p95": pct(rec.vdb,.95),
            "n_votes": len(rec.vote), "n_poll": len(rec.poll), "codes": {f"{k[0]}:{k[1]}":v for k,v in rec.codes.items()}}

def verify(rec):
    rows = db_rows("SELECT poll_id,user_id,option_id FROM votes")
    dups = db_rows("SELECT count(*) FROM (SELECT poll_id,user_id FROM votes GROUP BY 1,2 HAVING count(*)>1) x")[0][0]
    db = {(p,u):o for p,u,o in rows}
    lost = sum(1 for k,o in rec.accepted.items() if db.get(k) != o)
    return db, {"accepted": len(rec.accepted), "lost": lost, "dup_pairs": dups}

async def main():
    which = sys.argv[1]; out = {}
    if which == "main":
        rec = await run_phase(4, 300)
        db, v = verify(rec)
        five = sum(n for k,n in rec.codes.items() if isinstance(k[1], int) and k[1] >= 500) + rec.codes.get(("vote","exc"),0)
        out = {"summary": summarize(rec), "verify": v, "dup_sent": rec.dup_sent, "dup_idempotent_ok": rec.dup_ok, "5xx_or_exc": five}
    elif which == "fail":
        async def hook(rec):
            await asyncio.sleep(15)
            try:
                await asyncio.to_thread(subprocess.run, ["docker", "compose", "stop", "storage"], cwd=ROOT, check=True)
                rec.t_down = time.perf_counter()
                await asyncio.sleep(20)
            finally:
                await asyncio.to_thread(subprocess.run, ["docker", "compose", "up", "-d", "--wait", "storage"], cwd=ROOT, check=True)
            await asyncio.sleep(3)
        rec = await run_phase(4, 50, mid_hook=hook)
        await asyncio.sleep(1)
        db, v = verify(rec)
        rej = rec.rejected
        r503 = [x for x in rej if x[3]==503]
        slow = [x for x in rej if x[4] > 3000]
        # повтор всех отклонённых
        rec2 = Rec(); 
        async with aiohttp.ClientSession() as sess:
            for p,u,o,s,ms in rej:
                try:
                    async with sess.post(f"{BASE}/polls/{p}/vote/{o}", headers={"X-User-Id":str(u)}) as r:
                        b = await r.json(); rec2.code(("retry", r.status))
                        if r.status == 200: rec2.accepted[(p,u)] = b["option_id"]
                except Exception: rec2.code(("retry","exc"))
        db2, v2 = verify(rec2)
        pairs_rej = {(p,u) for p,u,_,_,_ in rej}
        out = {"summary": summarize(rec), "verify_before_retry": v, "rejected": len(rej), "rejected_503": len(r503),
               "rejected_slower_than_3s": len(slow), "max_reject_ms": max((x[4] for x in rej), default=None),
               "retry": {f"{k[0]}:{k[1]}":n for k,n in rec2.codes.items()}, "verify_after_retry": v2,
               "rejected_present_in_db_before_retry": sum(1 for k in pairs_rej if k in db),
               "retry_all_present_once": all(k in db2 for k in pairs_rej)}
    elif which == "stress":
        steps = []
        for rate in (4, 10, 20, 40, 80):
            rec = await run_phase(rate, 20, with_dup=False)
            s = summarize(rec); s["rate"] = rate; steps.append(s)
            print(rate, s["vote_p50"], s["vote_p95"], s["codes"], flush=True)
        out = {"steps": steps}
    if which == "stress2":
        steps = []
        for rate in (160, 320, 480):
            rec = await run_phase(rate, 10, with_dup=False)
            s = summarize(rec); s["rate"] = rate; steps.append(s)
            print(rate, s["vote_p50"], s["vote_p95"], s["codes"], flush=True)
        out = {"steps": steps}
    print(json.dumps(out, ensure_ascii=False, indent=1, default=str))
    result_dir = ROOT / "test-results"
    result_dir.mkdir(exist_ok=True)
    with (result_dir / f"result_{which}.json").open("w", encoding="utf-8") as result_file:
        json.dump(out, result_file, ensure_ascii=False, indent=1, default=str)

if __name__ == "__main__":
    asyncio.run(main())
