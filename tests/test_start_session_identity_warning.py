"""memory_start_session identity_warning (backlog_b91ec43f6763).

A missing claude_instance (or a dropped misspelled kwarg like agent=) leaves
the default "unknown". The reply must carry a loud identity_warning naming
the project's roster. Warn only: the session still starts.
"""

import json

import pytest

from shared_memory.state import active_sessions
from shared_memory.tools import messaging as messaging_mod
from shared_memory.tools import sessions as sessions_mod

# fakes (kept in this file: tests/ isn't importable)


class _FakeCollection:
    def __init__(self, rows=None):
        self.rows = rows or []

    def find_one(self, *a, **k):
        return None

    def find(self, filt=None, *a, **k):
        filt = filt or {}
        out = []
        for r in self.rows:
            tier = filt.get("tier")
            if isinstance(tier, dict) and r.get("tier") == tier.get("$ne"):
                continue
            if "project" in filt and r.get("project") != filt["project"]:
                continue
            out.append(r)
        return out

    def update_one(self, *a, **k):
        pass

    def insert_one(self, doc):
        pass

    def create_index(self, *a, **k):
        pass

    def count_documents(self, *a, **k):
        return 0


class _FakeMongo:
    def __init__(self):
        self._cols = {}

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        return self._cols.setdefault(name, _FakeCollection())


ROSTER = [
    {"project": "cerebro", "name": "madrox", "tier": "named"},
    {"project": "cerebro", "name": "sageMachine", "tier": "named"},
    {"project": "cerebro", "name": "old", "tier": "retired"},
    {"project": "cerebro", "name": "unknown", "tier": "pending"},
    {"project": "other", "name": "elsewhere", "tier": "named"},
]


@pytest.fixture
def _wired(monkeypatch):
    db = _FakeMongo()
    db._cols["registered_agents"] = _FakeCollection(ROSTER)
    db.projects.find_one = lambda *a, **k: {"name": "cerebro", "admins": ["human"]}
    monkeypatch.setattr(sessions_mod, "get_mongo", lambda: db)

    # No Chroma in CI: stub every Chroma-backed helper start_session touches.
    class _Coll:
        async def query(self, *a, **k):
            return {"documents": [[]], "metadatas": [[]], "ids": [[]], "distances": [[]]}

        async def get(self, *a, **k):
            return {"documents": [], "metadatas": [], "ids": []}

    async def _fake_get_chroma():
        return object()

    async def _fake_coll(*a, **k):
        return _Coll()

    async def _empty(*a, **k):
        return []

    monkeypatch.setattr(sessions_mod, "get_chroma", _fake_get_chroma)
    monkeypatch.setattr(sessions_mod, "get_project_collection", _fake_coll)
    monkeypatch.setattr(sessions_mod, "get_shared_collection", _fake_coll)
    monkeypatch.setattr(sessions_mod, "get_relevant_locks_for_session", lambda *a: [])
    monkeypatch.setattr(sessions_mod, "get_pending_signals", lambda *a: [])
    monkeypatch.setattr(sessions_mod, "get_blocking_others", lambda *a: [])
    monkeypatch.setattr(sessions_mod, "get_recent_modifications", _empty)
    monkeypatch.setattr(sessions_mod, "get_interface_updates", _empty)
    monkeypatch.setattr(
        messaging_mod, "inbox_lane_counts", lambda db, project, instance: {})
    active_sessions.clear()
    yield db
    active_sessions.clear()


async def _start(**kw):
    return json.loads(await sessions_mod.memory_start_session(
        project="cerebro", role_description="r", resume=True, **kw))


async def test_default_unknown_warns_with_roster(_wired):
    resp = await _start()
    w = resp["identity_warning"]
    assert "'unknown'" in w and "claude_instance=" in w
    assert "madrox, sageMachine" in w
    assert "old" not in w.split("Known agents")[1]  # retired excluded
    assert "elsewhere" not in w  # other project excluded
    assert resp["session_id"] in active_sessions  # warn only, never refuse


@pytest.mark.parametrize("name", ["", "Unknown", " unknown "])
async def test_blank_and_case_variants_warn(_wired, name):
    resp = await _start(claude_instance=name)
    assert "identity_warning" in resp


async def test_named_agent_no_warning(_wired):
    resp = await _start(claude_instance="madrox")
    assert "identity_warning" not in resp


def test_builder_suggestion_and_cap(_wired):
    db = _wired
    db._cols["registered_agents"] = _FakeCollection(
        [{"project": "p", "name": f"a{i:02d}", "tier": "named"} for i in range(30)])
    w = sessions_mod.build_identity_warning("p", suggested_name="a03", db=db)
    assert "matches 'a03'" in w
    assert "a24" in w and "a25" not in w and "(+5 more)." in w


def test_builder_db_failure_still_warns():
    class _Boom:
        @property
        def registered_agents(self):
            raise RuntimeError("down")
    w = sessions_mod.build_identity_warning("p", db=_Boom())
    assert "'unknown'" in w and "Known agents" not in w
