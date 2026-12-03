"""Run inside backend; creates only the explicitly named quest7_* test database."""
import json
import os
import shutil
import tempfile
from pathlib import Path
from unittest.mock import patch

import psycopg
from psycopg import sql

import migrate

database = os.environ["QUEST7_DATABASE"]
assert database.startswith("quest7_") and database.replace("_", "").isalnum()
with psycopg.connect(os.environ.get("DSN", ""), autocommit=True) as admin:
    assert admin.info.dbname != database
    admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(database)))

with patch.dict(os.environ, {"PGDATABASE": database, "DSN": ""}):
    expected = [path.name for path in sorted(migrate.DIRECTORY.glob("*.sql"))]
    assert all(state == "pending" for _, state in migrate.run("status"))
    assert migrate.run("apply", "0001_initial.sql") == ["0001_initial.sql"]
    with psycopg.connect() as conn:
        conn.execute("INSERT INTO users VALUES (10001, 'quest7-reader')")
        conn.execute("INSERT INTO clubs VALUES (10001, 'quest7-club')")
        conn.execute("INSERT INTO memberships VALUES (10001, 10001)")
        conn.execute("INSERT INTO polls VALUES (10001, 10001, 'quest7-poll', now() + interval '1 hour')")
        conn.execute("INSERT INTO options VALUES (10001, 10001, 'quest7-book')")
        conn.execute("INSERT INTO votes(poll_id,user_id,option_id) VALUES (10001,10001,10001)")
        assert conn.execute("SELECT to_regclass('memberships_user_idx')").fetchone()[0] is None

    applied = migrate.run("apply")
    assert applied == expected[1:]
    assert migrate.run("apply") == []
    assert all(state == "applied" for _, state in migrate.run("status"))
    with psycopg.connect() as conn:
        record = conn.execute("""SELECT u.id,u.name,c.name,p.title,o.book,v.option_id
            FROM votes v JOIN users u ON u.id=v.user_id
            JOIN polls p ON p.id=v.poll_id JOIN clubs c ON c.id=p.club_id
            JOIN options o ON o.id=v.option_id WHERE v.poll_id=10001""").fetchone()
        assert record == (10001, "quest7-reader", "quest7-club", "quest7-poll", "quest7-book", 10001)
        definition = conn.execute("SELECT indexdef FROM pg_indexes WHERE indexname='memberships_user_idx'").fetchone()[0]
        assert "(user_id)" in definition
        history = conn.execute("SELECT name,checksum,applied_at FROM schema_migrations ORDER BY name").fetchall()
        assert len(history) == len(expected) and all(len(row[1]) == 64 for row in history)

    with tempfile.TemporaryDirectory() as directory:
        for source in migrate.DIRECTORY.glob("*.sql"):
            shutil.copy(source, directory)
        failure = Path(directory, f"{max(int(name[:4]) for name in expected) + 1:04d}_failure.sql")
        failure.write_text("CREATE TABLE quest7_rollback_marker(id int); SELECT 1/0;", encoding="utf-8")
        with patch.object(migrate, "DIRECTORY", Path(directory)):
            try:
                migrate.run("apply")
                raise AssertionError("A broken migration must fail")
            except psycopg.errors.DivisionByZero:
                pass
        with psycopg.connect() as conn:
            assert conn.execute("SELECT to_regclass('quest7_rollback_marker')").fetchone()[0] is None
            assert conn.execute("SELECT count(*) FROM schema_migrations").fetchone()[0] == len(expected)
        failure.unlink()
        with Path(directory, "0001_initial.sql").open("a", encoding="utf-8") as changed:
            changed.write("\n-- altered after application\n")
        with patch.object(migrate, "DIRECTORY", Path(directory)):
            try:
                migrate.run("apply")
                raise AssertionError("Editing an applied migration must fail")
            except ValueError as error:
                assert "changed" in str(error)
        shutil.copy(migrate.DIRECTORY / "0001_initial.sql", directory)
        Path(directory, "0000_late_insert.sql").write_text("SELECT 1;", encoding="utf-8")
        with patch.object(migrate, "DIRECTORY", Path(directory)):
            try:
                migrate.run("apply")
                raise AssertionError("New migrations cannot precede applied migrations")
            except ValueError as error:
                assert "follow" in str(error)

print(json.dumps({
    "database": database,
    "applied_after_inserting_data": applied,
    "history": [[name, checksum, timestamp.isoformat()] for name, checksum, timestamp in history],
    "preserved_record": record,
    "index": definition,
    "repeat_applied": 0,
    "failed_migration_rolled_back": True,
    "changed_migration_rejected": True,
    "out_of_order_migration_rejected": True,
}))
