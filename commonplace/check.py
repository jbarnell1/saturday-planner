"""Run with python -m commonplace.check in the library image. Isolated transaction, no real records."""

from contextlib import contextmanager
from datetime import timedelta
from unittest.mock import patch

from fastapi import HTTPException
from pydantic import ValidationError

from . import api


def check():
    with api.db() as conn:

        class Sandbox:
            def execute(self, sql, *args):
                if sql != "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ":
                    return conn.execute(sql, *args)

        @contextmanager
        def isolated():
            with conn.transaction():
                yield Sandbox()

        with conn.transaction(force_rollback=True), patch.object(api, "db", isolated):
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            conn.execute("CREATE SCHEMA library_test")
            conn.execute("SET LOCAL search_path TO library_test")
            conn.execute(api.schema)
            conn.execute("INSERT INTO sources(name,enabled) VALUES ('listener',true)")
            try:
                api.feed("Bearer wrong")
                raise AssertionError
            except HTTPException as exc:
                assert exc.status_code == 403
            try:
                api.Fact(day=api.today(), code="check", text="must fail")
                raise AssertionError
            except ValidationError:
                pass
            batch = api.Batch(
                source="listener", revision=1, valid_seconds=600, facts=[api.Fact(day=api.today(), code="check")]
            )
            api.replace(batch)
            assert api.summary()["tip"]
            api.change(api.Change(action="pause"))
            assert not api.summary()["tip"]
            api.change(api.Change(action="resume"))
            conn.execute("UPDATE sources SET expires=now()-interval '1 second'")
            assert not api.home()["rows"]
            api.change(api.Change(action="revoke", source="listener"))
            assert not api.feeds()
            api.change(api.Change(action="enable", source="listener"))
            try:
                api.replace(batch)
                raise AssertionError
            except HTTPException as exc:
                assert exc.status_code == 409
            for title in ("Test A", "Test B"):
                api.change(api.Change(action="save", title=title, topic="Ideas", due=api.today() + timedelta(days=2)))
            a, b = api.home()["notes"]
            api.change(api.Change(action="link", id=a["id"], other=b["id"]))
            assert len(api.home()["links"]) == 1 and api.export().body.startswith(b"PK")
            api.change(api.Change(action="forget", id=a["id"], version=1))
            assert not api.home()["links"]
    print("Passed isolated database, privacy, expiry, link and vault checks")


if __name__ == "__main__":
    check()
