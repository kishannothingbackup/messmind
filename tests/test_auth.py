"""HTTP tests for MessMind accounts — register, login, per-user isolation.

Runs against a throwaway SQLite file so the real messmind.db is untouched.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

DB = "/tmp/test_messmind_auth.db"
if os.path.exists(DB):
    os.remove(DB)
os.environ["DATABASE_URL"] = f"sqlite:///{DB}"

from app import store  # noqa: E402
store._engine = None
store._Session = None

from fastapi.testclient import TestClient  # noqa: E402
from app.main import app  # noqa: E402

client = TestClient(app)


def _register(email, password="secret123"):
    return client.post("/api/auth/register",
                       json={"email": email, "password": password, "name": "Test"})


def _login(email, password="secret123"):
    return client.post("/api/auth/login",
                       json={"email": email, "password": password})


def test_register_then_login_then_me():
    r = _register("a@test.dev")
    assert r.status_code == 200, r.text
    assert r.json()["user"]["email"] == "a@test.dev"
    token = r.json()["token"]
    me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200
    assert me.json()["email"] == "a@test.dev"
    assert me.json()["demo"] is False


def test_duplicate_register_rejected_and_bad_password_rejected():
    assert _register("dup@test.dev").status_code == 200
    assert _register("dup@test.dev").status_code == 400
    assert _register("short@test.dev", "abc").status_code == 400
    assert _login("dup@test.dev", "wrongpass").status_code == 401
    assert _login("nobody@test.dev").status_code == 401


def test_invalid_token_is_401_not_demo():
    r = client.get("/api/week", headers={"Authorization": "Bearer nonsense"})
    assert r.status_code == 401


def test_demo_still_works_without_a_token():
    r = client.get("/api/auth/me")
    assert r.status_code == 200
    assert r.json()["demo"] is True
    r = client.get("/api/today?scenario=monday")
    assert r.status_code == 200
    assert r.json()["recommendation"]["type"] == "mess"


def test_two_users_have_separate_weeks():
    ta = _register("u1@test.dev").json()["token"]
    tb = _register("u2@test.dev").json()["token"]
    ha = {"Authorization": f"Bearer {ta}"}
    hb = {"Authorization": f"Bearer {tb}"}
    # Seed Thursday's state onto user A only; user B must stay untouched.
    seeded = client.post("/api/seed/thursday", headers=ha)
    assert seeded.status_code == 200, seeded.text
    week_a = client.get("/api/week", headers=ha).json()
    week_b = client.get("/api/week", headers=hb).json()
    assert len(week_a["pending_commits"]) >= 1
    assert week_a["unconfirmed"] > 0
    assert week_b["pending_commits"] == []
    assert week_b["unconfirmed"] == 0


def test_logout_revoke_token():
    token = _register("bye@test.dev").json()["token"]
    h = {"Authorization": f"Bearer {token}"}
    assert client.get("/api/auth/me", headers=h).status_code == 200
    assert client.post("/api/auth/logout", headers=h).status_code == 200
    assert client.get("/api/auth/me", headers=h).status_code == 401
