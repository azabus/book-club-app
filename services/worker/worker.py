"""Generate poll CSV reports from immutable snapshots stored in PostgreSQL."""
import argparse
import csv
import io
import json
import math
import os
import time
from uuid import UUID, uuid4

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb


def log(event, **fields):
    print(json.dumps({"event": event, **fields}, ensure_ascii=False, default=str), flush=True)


def claim(lease_seconds, job_id=None):
    token = uuid4()
    with psycopg.connect(os.environ.get("DSN", ""), row_factory=dict_row) as conn:
        job = conn.execute("""WITH candidate AS (
            SELECT id FROM report_jobs
            WHERE (status='queued' OR (status='running' AND lease_until<=clock_timestamp()))
              AND (%s::uuid IS NULL OR id=%s::uuid)
            ORDER BY created_at,id LIMIT 1 FOR UPDATE SKIP LOCKED
        ) UPDATE report_jobs j SET status='running', attempt=j.attempt+1,
            claim_token=%s, lease_until=clock_timestamp()+(%s * interval '1 second'), error=NULL
          FROM candidate c WHERE j.id=c.id
          RETURNING j.id,j.attempt,j.claim_token,j.lease_until,j.payload""",
          (job_id, job_id, token, lease_seconds)).fetchone()
    return job  # The claim is committed and the connection closed before processing starts.


def render_report(payload):
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(["book", "votes"])
    total = 0
    for option in payload["options"]:
        book, votes = option["book"], option["votes"]
        if not isinstance(book, str) or type(votes) is not int or votes < 0:
            raise ValueError("Invalid book or vote count in report snapshot")
        # CSV quoting alone does not prevent spreadsheet formula execution.
        if book.lstrip().startswith(("=", "+", "-", "@")) or book.startswith(("\t", "\r", "\n")):
            book = "'" + book
        writer.writerow([book, votes])
        total += votes
    return {"poll_id": payload["poll_id"], "title": payload["title"],
            "snapshot_at": payload["snapshot_at"], "total_votes": total, "csv": output.getvalue()}


def finish(job, result=None, error=None):
    with psycopg.connect(os.environ.get("DSN", "")) as conn:
        # Check the lease after acquiring the lock, including time spent waiting for it.
        conn.execute("SELECT id FROM report_jobs WHERE id=%s FOR UPDATE", (job["id"],))
        row = conn.execute("""UPDATE report_jobs SET status=%s,result=%s,error=%s,
            process_count=process_count+%s,lease_until=NULL,finished_at=clock_timestamp()
            WHERE id=%s AND status='running' AND claim_token=%s AND lease_until>clock_timestamp()
            RETURNING process_count""",
            ("failed" if error is not None else "succeeded", Jsonb(result) if result is not None else None,
             error, 0 if error is not None else 1, job["id"], job["claim_token"])).fetchone()
    return row is not None


def process_one(args):
    job = claim(args.lease_seconds, args.job_id)
    if job is None:
        return False
    identity = {"job_id": job["id"], "attempt": job["attempt"], "claim_token": job["claim_token"]}
    log("claimed", **identity, lease_until=job["lease_until"])
    if args.crash_after_claim:
        log("crash_after_claim", **identity)
        os._exit(2)
    # shortcut: no lease renewal, add token-checked heartbeats when real work can exceed the lease.
    time.sleep(args.delay_after_claim)
    try:
        time.sleep(args.work_seconds)
        result = render_report(job["payload"])
    except (KeyError, TypeError, ValueError) as error:
        saved = finish(job, error=str(error)[:500])
        log("failed" if saved else "stale_owner", **identity, error=str(error)[:500])
    else:
        saved = finish(job, result=result)
        log("succeeded" if saved else "stale_owner", **identity)
    return True


def seconds(value):
    number = float(value)
    if not math.isfinite(number) or number < 0:
        raise argparse.ArgumentTypeError("Seconds must be finite and non-negative")
    return number


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--job-id", type=UUID, help="Process only this job (requires --once)")
    parser.add_argument("--lease-seconds", type=seconds, default=30)
    parser.add_argument("--work-seconds", type=seconds, default=3, help="Simulated slow report generation")
    parser.add_argument("--delay-after-claim", type=seconds, default=0, help="Failure demonstration")
    parser.add_argument("--crash-after-claim", action="store_true")
    args = parser.parse_args()
    if args.lease_seconds == 0 or (args.job_id and not args.once):
        parser.error("Lease must be positive; --job-id requires --once")
    while True:
        try:
            worked = process_one(args)
        except psycopg.Error as error:
            log("database_error", error=str(error))
            if args.once:
                return 1
            time.sleep(1)
            continue
        if args.once:
            if not worked:
                log("idle", job_id=args.job_id)
            return 0
        if not worked:
            time.sleep(1)


if __name__ == "__main__":
    raise SystemExit(main())
