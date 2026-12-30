"""Run with python -m commonplace.check in the library image. Isolated transaction, no real records."""

from contextlib import contextmanager
from datetime import datetime, timedelta
from unittest.mock import patch

from fastapi import HTTPException
from pydantic import ValidationError

from . import api, guide, journal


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
            conn.execute("INSERT INTO sources(name,enabled) VALUES ('saturday',true),('keeper',true),('karakeep',true)")
            moment = api.memory.Moment(entry=1, day=api.today(), person="Alex", body="A moonlit walk")
            for _ in range(2):
                api.memory.save_moment(conn, moment, api.today())
            assert len([n for n in api.home()["notes"] if n["origin"] == "saturday"]) == 1
            for source, draft in [
                ("listener", api.memory.Capture(kind="moment", day=api.today(), body="A funny story")),
                ("karakeep", api.memory.Capture(kind="bookmark", day=api.today(), body="A garden project")),
                ("keeper", api.memory.Capture(kind="service", day=api.today(), item=23))
            ]:
                rev = next(r["revision"] for r in api.feeds() if r["name"] == source)
                update = api.Batch(source=source, revision=rev, facts=[], captures=[draft], valid_seconds=300)
                api.replace(update)
                [pending] = api.home()["captures"]
                assert all(n["body"] != draft.body for n in api.home()["notes"] if draft.body)
                api.change(api.Change(action="keep", id=pending["id"], source=source, title="Test"))
                assert any(n["origin"] == source and n["item"] == draft.item for n in api.home()["notes"])
                update.revision += 1
                api.replace(update)
                assert not api.home()["captures"]
            now = datetime.now(api.zone).replace(hour=10)
            api.change(api.Change(action="save", title="A story", topic="Sayings", inspire=True))
            [story] = [n for n in api.home()["notes"] if n["inspire"]]
            key = story["id"]
            conn.execute("UPDATE notes SET discover=true WHERE id=%s", (key,))
            assert api.photo_dates() == [api.today()]
            api.link_photos([api.PhotoResults(day=api.today(), assets=[key])])
            conn.execute("INSERT INTO photos VALUES(%s,%s)", (key, b"test"))
            assert conn.execute("SELECT count(*) AS n FROM photo_links").fetchone()["n"] == 1
            assert journal.arrange(api.home())["entries"][0]
            digest, _, invited = guide.inputs(conn, [], now)
            assert len(invited) == 1
            conn.execute("INSERT INTO guidance VALUES(true,%s,%s,now()+interval '5 minutes')", (digest, "note-"+key))
            assert guide.current(conn, [], now)["note"] == key
            conn.execute("UPDATE notes SET until_day=%s WHERE id=%s", (api.today()-timedelta(days=1), key))
            assert not guide.current(conn, [], now)
            api.change(api.Change(action="forget", id=key, version=1))
            for table in ("photos", "photo_links"):
                assert conn.execute(f"SELECT count(*) AS n FROM {table}").fetchone()["n"] == 0
            api.change(api.Change(action="revoke", source="saturday"))
            try:
                api.memory.save_moment(conn, moment, api.today())
                raise AssertionError
            except HTTPException as exc:
                assert exc.status_code == 409
    print("Passed isolated database, privacy, expiry, link and vault checks")


if __name__ == "__main__":
    check()
