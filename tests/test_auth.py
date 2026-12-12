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


def _register(username, password="secret123", name="Test"):
    body = {"username": username, "password": password}
    if name is not None:
        body["name"] = name
    return client.post("/api/auth/register", json=body)


def _login(username, password="secret123"):
    return client.post("/api/auth/login",
                       json={"username": username, "password": password})


def test_register_then_login_then_me():
    r = _register("alice")
    assert r.status_code == 200, r.text
    assert r.json()["user"]["username"] == "alice"
    # Login is case-insensitive on the username.
    login = _login("ALICE")
    assert login.status_code == 200, login.text
    token = login.json()["token"]
    me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200
    assert me.json()["username"] == "alice"
    assert me.json()["demo"] is False
    profile = client.get("/api/profile",
                         headers={"Authorization": f"Bearer {token}"})
    assert profile.json()["username"] == "alice"


def test_duplicate_username_any_case_is_409():
    assert _register("dupuser").status_code == 200
    r = _register("DupUser")
    assert r.status_code == 409
    assert r.json()["detail"] == "That username is taken"


def test_invalid_username_and_short_password_are_422():
    for bad in ("ab", "has space", "bad!name", "x" * 31, ""):
        r = _register(bad)
        assert r.status_code == 422, (bad, r.text)
        assert "Username" in r.json()["detail"]
    r = _register("shortpw", "abc")
    assert r.status_code == 422
    assert "Password" in r.json()["detail"]


def test_wrong_password_and_unknown_username_same_401():
    assert _register("carol").status_code == 200
    wrong = _login("carol", "wrongpass")
    unknown = _login("nobody_here")
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json()["detail"] == unknown.json()["detail"] == \
        "Wrong username or password"


def test_name_defaults_to_username():
    r = _register("noname_user", name=None)
    assert r.status_code == 200, r.text
    assert r.json()["user"]["name"] == "noname_user"


def test_invalid_token_is_401_not_demo():
    r = client.get("/api/week", headers={"Authorization": "Bearer nonsense"})
    assert r.status_code == 401


def test_demo_still_works_without_a_token():
    r = client.get("/api/auth/me")
    assert r.status_code == 200
    assert r.json()["demo"] is True
    assert r.json()["username"] == "judge"  # judge demo account
    r = client.get("/api/today?scenario=monday")
    assert r.status_code == 200
    assert r.json()["recommendation"]["type"] == "mess"


def test_two_users_have_separate_weeks():
    ta = _register("user_one").json()["token"]
    tb = _register("user_two").json()["token"]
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
    token = _register("bye_user").json()["token"]
    h = {"Authorization": f"Bearer {token}"}
    assert client.get("/api/auth/me", headers=h).status_code == 200
    assert client.post("/api/auth/logout", headers=h).status_code == 200
    assert client.get("/api/auth/me", headers=h).status_code == 401
