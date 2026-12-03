"""Run in the worker image; temporary fixtures exercise PostgreSQL fencing."""
import csv
import io
import os
import secrets
import unittest
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from uuid import uuid4

import psycopg
from psycopg.types.json import Jsonb

import worker


class WorkerTest(unittest.TestCase):
    def setUp(self):
        self.poll = -secrets.randbelow(1_000_000_000) - 1
        self.payload = {"poll_id": self.poll, "title": "worker test", "snapshot_at": "2026-11-21T00:00:00+00:00",
                        "options": [{"book": 'Book, "A"\npart 2', "votes": 2}, {"book": "=2+2", "votes": 1}]}
        with psycopg.connect(os.environ.get("DSN", "")) as conn:
            conn.execute("INSERT INTO users VALUES (%s,'worker test')", (self.poll,))
            conn.execute("INSERT INTO clubs VALUES (%s,'worker test')", (self.poll,))
            conn.execute("INSERT INTO polls VALUES (%s,%s,'worker test',now())", (self.poll, self.poll))

    def tearDown(self):
        with psycopg.connect(os.environ.get("DSN", "")) as conn:
            conn.execute("DELETE FROM report_jobs WHERE poll_id=%s", (self.poll,))
            conn.execute("DELETE FROM polls WHERE id=%s", (self.poll,))
            conn.execute("DELETE FROM clubs WHERE id=%s", (self.poll,))
            conn.execute("DELETE FROM users WHERE id=%s", (self.poll,))

    def enqueue(self, payload=None):
        job_id = uuid4()
        with psycopg.connect(os.environ.get("DSN", "")) as conn:
            conn.execute("INSERT INTO report_jobs(id,poll_id,requested_by,payload) VALUES (%s,%s,%s,%s)",
                         (job_id, self.poll, self.poll, Jsonb(self.payload if payload is None else payload)))
        return job_id

    def test_csv_quotes_and_spreadsheet_formulas(self):
        report = worker.render_report(self.payload)
        self.assertEqual(report["total_votes"], 3)
        self.assertEqual(list(csv.reader(io.StringIO(report["csv"]))),
                         [["book", "votes"], ['Book, "A"\npart 2', "2"], ["'=2+2", "1"]])
        empty = worker.render_report({**self.payload, "options": []})
        self.assertEqual(empty["total_votes"], 0)

    def test_one_claim_and_one_committed_result(self):
        job_id = self.enqueue()
        with ThreadPoolExecutor(max_workers=2) as executor:
            claims = list(executor.map(lambda _: worker.claim(10, job_id), range(2)))
        owners = [job for job in claims if job is not None]
        self.assertEqual(len(owners), 1)
        self.assertEqual(owners[0]["attempt"], 1)
        result = worker.render_report(owners[0]["payload"])
        self.assertTrue(worker.finish(owners[0], result=result))
        self.assertFalse(worker.finish(owners[0], result={"csv": "duplicate"}))

    def test_lease_checked_after_waiting_for_row_lock(self):
        job_id = self.enqueue()
        first = worker.claim(0.5, job_id)
        with psycopg.connect(os.environ.get("DSN", "")) as blocker:
            blocker.execute("SELECT id FROM report_jobs WHERE id=%s FOR UPDATE", (job_id,))
            with ThreadPoolExecutor(max_workers=1) as executor:
                pending = executor.submit(worker.finish, first, result={"csv": "too late"})
                blocker.execute("SELECT pg_sleep(0.7)")
                blocker.commit()
                self.assertFalse(pending.result(timeout=10))
        second = worker.claim(10, job_id)
        self.assertNotEqual(first["claim_token"], second["claim_token"])
        result = worker.render_report(second["payload"])
        self.assertTrue(worker.finish(second, result=result))
        self.assertFalse(worker.finish(first, result={"csv": "stale overwrite"}))
        with psycopg.connect(os.environ.get("DSN", "")) as conn:
            stored, count = conn.execute("SELECT result,process_count FROM report_jobs WHERE id=%s", (job_id,)).fetchone()
            self.assertEqual(stored, result)
            self.assertEqual(count, 1)

    def test_bad_snapshot_is_terminal_failure(self):
        job_id = self.enqueue({**self.payload, "options": [{"book": "broken", "votes": -1}]})
        args = SimpleNamespace(lease_seconds=10, job_id=job_id, crash_after_claim=False,
                               delay_after_claim=0, work_seconds=0)
        self.assertTrue(worker.process_one(args))
        with psycopg.connect(os.environ.get("DSN", "")) as conn:
            status, result, error, count = conn.execute(
                "SELECT status,result,error,process_count FROM report_jobs WHERE id=%s", (job_id,)).fetchone()
            self.assertEqual(status, "failed")
            self.assertIsNone(result)
            self.assertTrue(error)
            self.assertEqual(count, 0)
        self.assertIsNone(worker.claim(10, job_id))

    def test_enqueue_rollback_does_not_publish_job(self):
        job_id = uuid4()
        with psycopg.connect(os.environ.get("DSN", "")) as conn:
            conn.execute("INSERT INTO report_jobs(id,poll_id,requested_by,payload) VALUES (%s,%s,%s,%s)",
                         (job_id, self.poll, self.poll, Jsonb(self.payload)))
            conn.rollback()
        self.assertIsNone(worker.claim(10, job_id))


if __name__ == "__main__":
    unittest.main()
