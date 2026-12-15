"""Shared helpers for the SCRUM-20, 131, 137, 138 and 139 tests.

FastAPI's TestClient needs httpx, which is not a dependency of this package,
so requests go straight through the ASGI app with `call_app`.
"""

import asyncio
import json
import os
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from ai.contracts.hmac import sign

AI_DIR = Path(__file__).resolve().parents[1]
REPO_DIR = AI_DIR.parent
EXAMPLES_DIR = AI_DIR / "contracts" / "fixtures" / "examples"
SEARCH_FIXTURES_DIR = AI_DIR / "contracts" / "fixtures" / "search"

TEST_SECRET = "scrum-test-secret"


def load_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def call_app(app, method: str, path: str, body: bytes = b"", headers: dict | None = None):
    """Send one HTTP request to an ASGI app. Returns (status, parsed body)."""
    raw_headers = [(key.lower().encode(), value.encode()) for key, value in (headers or {}).items()]
    if body:
        raw_headers.append((b"content-type", b"application/json"))
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "root_path": "",
        "headers": raw_headers,
        "client": ("testclient", 50000),
        "server": ("testserver", 80),
    }
    messages: list[dict] = []
    delivered = False

    async def receive():
        nonlocal delivered
        if not delivered:
            delivered = True
            return {"type": "http.request", "body": body, "more_body": False}
        return {"type": "http.disconnect"}

    async def send(message):
        messages.append(message)

    try:
        asyncio.run(app(scope, receive, send))
    except Exception:
        # Starlette sends the 500 response and then re-raises the error.
        if not any(m["type"] == "http.response.start" for m in messages):
            raise

    status = next(m["status"] for m in messages if m["type"] == "http.response.start")
    raw = b"".join(m.get("body", b"") for m in messages if m["type"] == "http.response.body")
    try:
        parsed = json.loads(raw) if raw else None
    except ValueError:
        parsed = raw.decode(errors="replace")
    return status, parsed


def signed_headers(
    method: str,
    path: str,
    body: bytes = b"",
    secret: str = TEST_SECRET,
    timestamp: str | None = None,
    service: str = "backend",
) -> dict:
    timestamp = timestamp or str(int(time.time()))
    return {
        "X-Shawaf-Service": service,
        "X-Shawaf-Timestamp": timestamp,
        "X-Shawaf-Signature": "v1=" + sign(secret, timestamp, method, path, body),
        "X-Request-Id": "req-test",
    }


@pytest.fixture
def hmac_secret(monkeypatch):
    monkeypatch.setenv("NEST_TO_AI_HMAC_SECRET", TEST_SECRET)
    return TEST_SECRET


@pytest.fixture
def unconnected(monkeypatch):
    monkeypatch.setenv("PACKAGE_MODE", "unconnected")


@pytest.fixture
def fake_vendor(monkeypatch):
    """Put a stand-in vendor module behind load_vendor in all three package modules.

    The test sets `vendor.index_video`, `vendor.search` or `vendor.detect_events`.
    `vendor.calls` records every call so a test can see what reached the package.
    """
    vendor = SimpleNamespace(calls=[])
    loaded: list[str] = []

    def load_vendor(name):
        loaded.append(name)
        return vendor

    for module in ("ai.packages.index", "ai.packages.search", "ai.packages.events"):
        monkeypatch.setattr(f"{module}.load_vendor", load_vendor)
    vendor.loaded = loaded
    return vendor


# ---- SCRUM-138 database tests -------------------------------------------------


def pytest_collection_modifyitems(config, items):
    if os.environ.get("TEST_DATABASE_URL"):
        return
    skip = pytest.mark.skip(reason="set TEST_DATABASE_URL to a disposable Postgres superuser URL")
    for item in items:
        if "db" in item.keywords:
            item.add_marker(skip)


TEST_DB_NAME = "shawaf_scrum138_test"


@pytest.fixture(scope="session")
def migrated_db():
    """Fresh database: deployment/postgres/init.sql, then `alembic upgrade head` as shawaf_ai.

    Returns SQLAlchemy URLs for the superuser, shawaf_app and shawaf_ai.
    Drops and recreates the test database and both roles, so point
    TEST_DATABASE_URL only at a throwaway server.
    """
    import psycopg
    from alembic import command
    from alembic.config import Config
    from sqlalchemy.engine import make_url

    admin = make_url(os.environ["TEST_DATABASE_URL"]).set(drivername="postgresql+psycopg")
    admin_dsn = admin.set(drivername="postgresql").render_as_string(hide_password=False)

    with psycopg.connect(admin_dsn, autocommit=True) as conn:
        conn.execute(f"DROP DATABASE IF EXISTS {TEST_DB_NAME} WITH (FORCE)")
        conn.execute("DROP ROLE IF EXISTS shawaf_app")
        conn.execute("DROP ROLE IF EXISTS shawaf_ai")
        conn.execute(f"CREATE DATABASE {TEST_DB_NAME}")

    test_admin = admin.set(database=TEST_DB_NAME)
    init_sql = (REPO_DIR / "deployment" / "postgres" / "init.sql").read_text(encoding="utf-8")
    with psycopg.connect(
        test_admin.set(drivername="postgresql").render_as_string(hide_password=False), autocommit=True
    ) as conn:
        conn.execute(init_sql)

    urls = SimpleNamespace(
        admin=test_admin,
        app=test_admin.set(username="shawaf_app", password="shawaf_app"),
        ai=test_admin.set(username="shawaf_ai", password="shawaf_ai"),
    )

    config = Config(str(AI_DIR / "persistence" / "alembic.ini"))
    config.set_main_option(
        "sqlalchemy.url", urls.ai.render_as_string(hide_password=False).replace("%", "%%")
    )
    command.upgrade(config, "head")
    return urls
