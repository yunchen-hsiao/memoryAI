"""Test setup: dummy configuration and an in-memory fake of the Supabase client."""

from __future__ import annotations

import os
import sys
import uuid
from types import SimpleNamespace

import pytest

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BACKEND_DIR)

# Must be set before app modules are imported. Never real secrets.
os.environ.update({
    "ENCRYPTION_KEY": "ZmDfcTF7_60GrrY167zsiPd67pEvs0aGOv2oasOM1Pg=",
    "GEMINI_API_KEY": "test",
    "COHERE_API_KEY": "test",
    "SUPABASE_URL": "https://example.supabase.co",
    "SUPABASE_SERVICE_ROLE_KEY": "eyJhbGciOiJIUzI1NiJ9.eyJyb2xlIjoic2VydmljZV9yb2xlIn0.test",
    "SELF_REFERENCE_NAMES": "測試本人",
    "APP_TIMEZONE": "Asia/Taipei",
})
for name in ("NEO4J_URI", "NEO4J_USERNAME", "NEO4J_PASSWORD"):
    os.environ.pop(name, None)


class _Result(SimpleNamespace):
    pass


class FakeQuery:
    def __init__(self, db: "FakeSupabase", table: str):
        self.db, self.table_name = db, table
        self.filters: list = []
        self.op = "select"
        self.payload = None
        self._range = None
        self._limit = None
        self._order: list = []
        self.columns = "*"

    # builders
    def select(self, columns="*"):
        self.op, self.columns = "select", columns
        return self

    def insert(self, payload):
        self.op, self.payload = "insert", payload
        return self

    def upsert(self, payload, **_):
        self.op, self.payload = "upsert", payload
        return self

    def update(self, payload):
        self.op, self.payload = "update", payload
        return self

    def delete(self):
        self.op = "delete"
        return self

    def eq(self, column, value):
        self.filters.append(lambda r: str(r.get(column)) == str(value))
        return self

    def in_(self, column, values):
        values = {str(v) for v in values}
        self.filters.append(lambda r: str(r.get(column)) in values)
        return self

    def gte(self, column, value):
        self.filters.append(lambda r: (r.get(column) or "") >= value)
        return self

    def lte(self, column, value):
        self.filters.append(lambda r: (r.get(column) or "") <= value)
        return self

    def order(self, column, desc=False):
        self._order.append((column, desc))
        return self

    def limit(self, n):
        self._limit = n
        return self

    def range(self, start, end):
        self._range = (start, end)
        return self

    def execute(self):
        rows = self.db.tables.setdefault(self.table_name, [])
        if self.table_name in self.db.fail_tables:
            raise RuntimeError(f"relation {self.table_name} does not exist")
        if self.op in ("insert", "upsert"):
            items = self.payload if isinstance(self.payload, list) else [self.payload]
            out = []
            for item in items:
                record = dict(item)
                record.setdefault("id", str(uuid.uuid4()))
                if self.op == "upsert" and "user_id" in record:
                    rows[:] = [r for r in rows if r.get("user_id") != record["user_id"]
                               or self.table_name != "user_contexts"]
                rows.append(record)
                out.append(dict(record))
            self.db.writes.append((self.table_name, self.op, out))
            return _Result(data=out)
        matched = [r for r in rows if all(f(r) for f in self.filters)]
        if self.op == "update":
            for r in matched:
                r.update(self.payload)
            self.db.writes.append((self.table_name, "update", matched))
            return _Result(data=[dict(r) for r in matched])
        if self.op == "delete":
            rows[:] = [r for r in rows if r not in matched]
            self.db.writes.append((self.table_name, "delete", matched))
            return _Result(data=matched)
        for column, desc in reversed(self._order):
            matched.sort(key=lambda r: str(r.get(column) or ""), reverse=desc)
        if self._range:
            matched = matched[self._range[0]:self._range[1] + 1]
        if self._limit is not None:
            matched = matched[:self._limit]
        return _Result(data=[dict(r) for r in matched])


class FakeSupabase:
    def __init__(self):
        self.tables: dict[str, list[dict]] = {}
        self.writes: list = []
        self.rpc_calls: list = []
        self.rpc_results: dict = {}
        self.fail_tables: set[str] = set()
        self.auth = SimpleNamespace(get_user=lambda token: SimpleNamespace(
            user=SimpleNamespace(id="00000000-0000-0000-0000-000000000001", email="t@example.com")
            if token == "good" else None))

    def table(self, name):
        return FakeQuery(self, name)

    def rpc(self, name, params):
        self.rpc_calls.append((name, params))
        result = self.rpc_results.get(name, [])
        return SimpleNamespace(execute=lambda: _Result(data=result(params) if callable(result) else result))


USER_ID = "00000000-0000-0000-0000-000000000001"


@pytest.fixture
def fake_db(monkeypatch):
    db = FakeSupabase()
    import app_core
    from routers import chat, dashboard, graph, imports, memories, people, reports, system

    for module in (app_core, chat, dashboard, graph, imports, memories, people, reports, system):
        monkeypatch.setattr(module, "supabase", db, raising=False)
    from services import memory_index

    memory_index._cache.clear()
    return db


@pytest.fixture
def client(fake_db):
    from fastapi.testclient import TestClient

    import main

    return TestClient(main.app, headers={"Authorization": "Bearer good"})
