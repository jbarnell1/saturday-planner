"""Shared fixtures: an in-memory database with the demo seed, a clock that can be set, and a
scripted stand-in for the Anthropic client. No test touches the network."""

from __future__ import annotations

import dataclasses
import sys
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).parent))

from saturday.claude import Claude  # noqa: E402
from saturday.config import load  # noqa: E402
from saturday.db import DB  # noqa: E402
from saturday.notify import Notifier  # noqa: E402
from saturday.plans import Planner  # noqa: E402
from saturday.scheduler import Jobs  # noqa: E402
from saturday.seed import load_seed  # noqa: E402

DEMO_SEED = Path(__file__).parent.parent / "src" / "saturday" / "seeds" / "demo.yaml"


class Clock:
    def __init__(self, tz):
        self.tz = tz
        self.now = datetime(2027, 3, 3, 6, 0, tzinfo=tz)  # a Wednesday morning

    def set(self, *args) -> None:
        self.now = datetime(*args, tzinfo=self.tz)

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture(autouse=True)
def no_google_routes(monkeypatch):
    """A planner made with a Maps key asks Google for drive times. In tests that must never
    leave the machine: without a stand-in of its own, the request fails as if offline."""
    import urllib.error

    def offline(method, url, headers, body):
        raise urllib.error.URLError("no network in tests")
    monkeypatch.setattr("saturday.routes._http", offline)


@pytest.fixture
def settings(tmp_path):
    base = load({"SAT_ENV_FILE": str(tmp_path / "none.env"), "SAT_DATA_DIR": str(tmp_path)})
    return dataclasses.replace(base, forecast="off", auth="none", scheduler=False, api_key="")


@pytest.fixture
def db():
    database = DB(":memory:")
    load_seed(database, DEMO_SEED)
    # Without wildcards unless a test asks: they are tested on their own.
    database.set_setting("wildcard_every", 0)
    return database


@pytest.fixture
def clock(settings):
    return Clock(settings.tz)


@pytest.fixture
def planner(db, settings, clock):
    return Planner(db, settings, clock=clock)


@pytest.fixture
def user(db):
    return next(u for u in db.users() if u["role"] == "planner")


# --- a scripted Anthropic client ---------------------------------------------------------------


def text(value: str):
    return SimpleNamespace(type="text", text=value)


def tool_use(name: str, input: dict, id: str | None = None):
    return SimpleNamespace(type="tool_use", name=name, input=input, id=id or f"toolu_{name}")


def response(*blocks, stop_reason: str | None = None, usage: dict | None = None, model: str | None = None):
    if stop_reason is None:
        stop_reason = "tool_use" if any(b.type == "tool_use" for b in blocks) else "end_turn"
    figures = {"input_tokens": 1000, "output_tokens": 100, "cache_read_input_tokens": 0,
               "cache_creation_input_tokens": 0, "server_tool_use": None}
    figures.update(usage or {})
    return SimpleNamespace(content=list(blocks), stop_reason=stop_reason, model=model,
                           usage=SimpleNamespace(**figures))


class FakeClient:
    """Plays back a script. Each step is a response, or a function of the request that returns
    one (so a test can look at the tool results Claude was sent), or an exception to raise."""

    def __init__(self, script):
        self.script = list(script)
        self.requests: list[dict] = []
        self.messages = SimpleNamespace(create=self._create)
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._create))

    def with_options(self, **_):
        return self

    def _create(self, **kwargs):
        self.requests.append(kwargs)
        if not self.script:
            return response(text("Done."))
        step = self.script.pop(0)
        if isinstance(step, Exception):
            raise step
        return step(kwargs) if callable(step) else step

    def tool_results(self, index: int = -1) -> list[dict]:
        """The tool results in the last user message of a request."""
        content = self.requests[index]["messages"][-1]["content"]
        return [c for c in content if isinstance(c, dict) and c.get("type") == "tool_result"]


@pytest.fixture
def fake():
    def make(script):
        return FakeClient(script)
    return make


@pytest.fixture
def claude_with(planner, settings):
    def make(script):
        client = FakeClient(script)
        return Claude(planner, settings, client=client), client
    return make


@pytest.fixture
def jobs_with(planner, settings, db):
    def make(script=None, posts=None):
        client = FakeClient(script or [])
        claude = Claude(planner, settings, client=client if script is not None else None)
        sent = posts if posts is not None else []
        notifier = Notifier(db, settings, post=lambda url, body, headers: sent.append((url, body, headers)))
        return Jobs(planner, claude, notifier), sent
    return make
