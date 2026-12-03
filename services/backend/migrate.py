"""Ordered, transactional SQL migrations using the existing psycopg dependency."""
import argparse
import hashlib
import os
from pathlib import Path

import psycopg

DIRECTORY = Path(__file__).with_name("migrations")


def run(command, target=None):
    files = sorted(DIRECTORY.glob("[0-9][0-9][0-9][0-9]_*.sql"))
    names = [path.name for path in files]
    if not files or len({name[:4] for name in names}) != len(names):
        raise ValueError("Migrations must have unique four-digit numbers")
    if target and target not in names:
        raise ValueError(f"Unknown target migration: {target}")
    scripts = {path.name: path.read_text(encoding="utf-8").encode("utf-8") for path in files}
    checksums = {name: hashlib.sha256(body).hexdigest() for name, body in scripts.items()}
    with psycopg.connect(os.environ.get("DSN", ""), autocommit=True) as conn:
        # A session lock serializes migration runners, including multiple backend replicas.
        conn.execute("SELECT pg_advisory_lock(719861)")
        exists = conn.execute("SELECT to_regclass('public.schema_migrations') IS NOT NULL").fetchone()[0]
        if not exists and command == "apply":
            conn.execute("""CREATE TABLE schema_migrations (
                name text PRIMARY KEY,
                checksum char(64) NOT NULL,
                applied_at timestamptz NOT NULL DEFAULT now())""")
            exists = True
        applied = dict(conn.execute("SELECT name, checksum FROM schema_migrations").fetchall()) if exists else {}
        if set(applied) - set(names):
            raise ValueError("Database has migrations missing from this checkout; use the matching release")
        for name, checksum in applied.items():
            if checksums[name] != checksum:
                raise ValueError(f"Applied migration was changed: {name}")
        if applied and any(name not in applied and name < max(applied) for name in names):
            raise ValueError("New migrations must follow all applied migrations")
        done = []
        for path in files:
            name = path.name
            if command == "status":
                done.append((name, "applied" if name in applied else "pending"))
            elif name not in applied:
                with conn.transaction():
                    conn.execute(scripts[name].decode("utf-8"))
                    conn.execute("INSERT INTO schema_migrations(name, checksum) VALUES (%s, %s)", (name, checksums[name]))
                done.append(name)
            if target == name:
                break
        return done


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["apply", "status"])
    parser.add_argument("--to", help="Apply through this filename, without downgrading later migrations")
    args = parser.parse_args()
    try:
        result = run(args.command, args.to)
        for row in result:
            print(" ".join(row) if isinstance(row, tuple) else f"applied {row}")
        if args.command == "apply" and not result:
            print("No pending migrations")
    except (ValueError, psycopg.Error) as error:
        parser.exit(1, f"Migration failed: {error}\n")
