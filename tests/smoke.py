"""Run inside backend; HTTP requests go through the frontend proxy."""
import json
import os
import secrets
import unittest
from concurrent.futures import ThreadPoolExecutor
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import psycopg


class VotingSmokeTest(unittest.TestCase):
    def test_voting_through_frontend(self):
        fixture_id = -secrets.randbelow(1_000_000_000) - 1
        other_id = fixture_id - 1
        with psycopg.connect(os.environ.get("DSN", "")) as conn:
            conn.execute("INSERT INTO users VALUES (%s, 'smoke member'), (%s, 'smoke outsider')", (fixture_id, other_id))
            conn.execute("INSERT INTO clubs VALUES (%s, 'smoke club')", (fixture_id,))
            conn.execute("INSERT INTO memberships VALUES (%s, %s)", (fixture_id, fixture_id))
            conn.execute("INSERT INTO polls VALUES (%s, %s, 'smoke poll', now() + interval '1 hour')", (fixture_id, fixture_id))
            conn.execute("INSERT INTO options VALUES (%s, %s, 'smoke book'), (%s, %s, 'other book')", (fixture_id, fixture_id, other_id, fixture_id))

        def request(path, method="GET", user=fixture_id):
            req = Request("http://frontend" + path, method=method, headers={"X-User-Id": str(user)})
            try:
                with urlopen(req, timeout=10) as response:
                    return response.status, response.read()
            except HTTPError as error:
                return error.code, error.read()

        try:
            status, page = request("/")
            self.assertEqual(status, 200)
            self.assertIn(b"<html", page)
            status, body = request("/health")
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(body), {"status": "ok"})
            status, body = request(f"/polls/{fixture_id}")
            self.assertEqual(status, 200)
            self.assertIsNone(json.loads(body)["my_vote"])
            self.assertEqual(request(f"/polls/{fixture_id}", user=other_id)[0], 403)
            self.assertEqual(request(f"/polls/{fixture_id}/vote/{fixture_id}", "POST", other_id)[0], 403)
            self.assertEqual(request(f"/polls/{fixture_id}/vote/0", "POST")[0], 400)

            vote_path = f"/polls/{fixture_id}/vote/{fixture_id}"
            with ThreadPoolExecutor(max_workers=8) as executor:
                responses = list(executor.map(lambda _: request(vote_path, "POST"), range(8)))
            self.assertTrue(all(status == 200 for status, _ in responses))
            statuses = [json.loads(body)["status"] for _, body in responses]
            self.assertEqual(statuses.count("accepted"), 1)
            self.assertEqual(statuses.count("already"), 7)

            status, body = request(f"/polls/{fixture_id}/vote/{other_id}", "POST")
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(body), {"status": "already", "option_id": fixture_id})
            status, body = request(f"/polls/{fixture_id}")
            self.assertEqual(status, 200)
            poll = json.loads(body)
            self.assertEqual(poll["my_vote"], fixture_id)
            self.assertEqual(sum(option["votes"] for option in poll["options"]), 1)
            status, body = request(f"/polls/{fixture_id}/results")
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(body), {"counts": {str(fixture_id): 1}})

            with psycopg.connect(os.environ.get("DSN", "")) as conn:
                votes = conn.execute("SELECT user_id, option_id FROM votes WHERE poll_id=%s", (fixture_id,)).fetchall()
                self.assertEqual(votes, [(fixture_id, fixture_id)])
                conn.execute("UPDATE polls SET closes_at=now() - interval '1 second' WHERE id=%s", (fixture_id,))
            self.assertEqual(request(vote_path, "POST")[0], 409)
        finally:
            with psycopg.connect(os.environ.get("DSN", "")) as conn:
                conn.execute("DELETE FROM votes WHERE poll_id=%s", (fixture_id,))
                conn.execute("DELETE FROM options WHERE poll_id=%s", (fixture_id,))
                conn.execute("DELETE FROM polls WHERE id=%s", (fixture_id,))
                conn.execute("DELETE FROM memberships WHERE club_id=%s", (fixture_id,))
                conn.execute("DELETE FROM clubs WHERE id=%s", (fixture_id,))
                conn.execute("DELETE FROM users WHERE id IN (%s, %s)", (fixture_id, other_id))


if __name__ == "__main__":
    unittest.main()
