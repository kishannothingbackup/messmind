"""Judge demo account: seeded history, patterns, report, reset.

The shared demo user (no token) is a judging account with five past
weeks of patterned history plus a lived-in current week, seeded
relative to today. Real registered users must stay untouched.
Runs against a throwaway SQLite file.
"""
import os
import sys
from datetime import datetime, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

DB = "/tmp/test_messmind_demo_judge.db"
if os.path.exists(DB):
    os.remove(DB)
os.environ["DATABASE_URL"] = f"sqlite:///{DB}"

from app import store  # noqa: E402
store._engine = None
store._Session = None

from fastapi.testclient import TestClient  # noqa: E402
from app.engine import decide  # noqa: E402
from app.main import app  # noqa: E402

client = TestClient(app)


def _event_count():
    db = store.session()
    try:
        return (db.query(store.LearningEvent)
                .filter_by(user_id="demo").count())
    finally:
        db.close()


def test_demo_profile_is_judge_account():
    r = client.get("/api/profile")  # no token = demo
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["name"] == "Judge Demo"
    assert body["username"] == "judge"
    assert body["weekly_allowance"] == 1000
    me = client.get("/api/auth/me").json()
    assert me == {"id": "demo", "username": "judge",
                  "name": "Judge Demo", "demo": True}


def test_demo_learned_patterns_and_report_immediately():
    r = client.get("/api/profile/learned")
    assert r.status_code == 200, r.text
    body = r.json()
    kinds = {(p["kind"], p["weekday"], p["meal"])
             for p in body["patterns"]}
    assert ("prefers_fast", 2, "lunch") in kinds       # Wed lunches
    assert ("dinner_out_habit", 4, "dinner") in kinds  # Fri shawarma
    assert ("avoids_mess", 1, "dinner") in kinds       # Tue appam skip
    assert any(p["kind"] == "shop_affinity"
               and p.get("shop_id") == "al_taza"
               for p in body["patterns"])
    assert body["event_count"] > 50
    report = body["memory_report"]
    assert report and "seeded history" in report
    assert "Fridays" in report and "Wednesday lunch" in report


def test_demo_week_is_lived_in_not_untouched():
    body = client.get("/api/week").json()
    spent = body["confirmed_spent"] + body["unconfirmed"]
    assert spent > 0, body
    today = client.get("/api/today").json()
    assert today["budget"]["money_left"] == 1000 - spent
    assert today["budget"]["money_left"] < 1000
    assert body["history"], "recent history must not be empty"
    assert body["pending_commits"], "one lazy check-in should pend"


def test_demo_squad_has_labelled_demo_friends():
    squad = client.get("/api/squad").json()
    assert len(squad) == 2
    assert all(m["name"].startswith("Demo friend") for m in squad)
    assert all(m["linked"] is False for m in squad)


def test_demo_decision_context_has_history_and_patterns():
    db = store.session()
    try:
        user = store.get_or_create_user(db, "demo")
        # Next Wednesday lunch: the prefers_fast pattern must be in
        # the snapshot the ranker/engine see, with real history.
        now = store.now_ist()
        wed = now + timedelta(days=(2 - now.weekday()) % 7 or 7)
        wed = wed.replace(hour=13, minute=0, second=0, microsecond=0)
        snap = store.build_snapshot(db, user, wed)
        assert snap["history"], snap
        assert any(p["kind"] == "prefers_fast" and p["weekday"] == 2
                   for p in snap["learned"]), snap["learned"]
        decision = decide(snap)
        assert decision["recommendation"] is not None
        assert decision["learned_notes"], decision
    finally:
        db.close()


def test_demo_seeding_idempotent():
    before = _event_count()
    client.get("/api/profile")
    client.get("/api/today")
    client.get("/api/profile/learned")
    assert _event_count() == before


def test_demo_reset_restores_judge_state():
    # Judge interacts: a commit and a profile change.
    client.put("/api/profile", json={"weekly_allowance": 555,
                                     "name": "Changed"})
    r = client.post("/api/reset")
    assert r.status_code == 200, r.text
    body = client.get("/api/profile").json()
    assert body["name"] == "Judge Demo"
    assert body["weekly_allowance"] == 1000
    # Reset is deterministic: a second reset lands on the same count
    # (other test files may have logged demo events before this one).
    seeded = _event_count()
    assert seeded > 50
    client.post("/api/reset")
    assert _event_count() == seeded
    learned = client.get("/api/profile/learned").json()
    assert learned["patterns"] and learned["memory_report"]


def test_demo_conversion_wipes_preexisting_test_state_once():
    # Simulate the production demo user before this change: junk
    # events, no judge marker. First access converts it.
    db = store.session()
    try:
        db.query(store.LearningEvent).filter_by(user_id="demo").delete()
        db.query(store.UserMemory).filter_by(user_id="demo").delete()
        db.add(store.LearningEvent(
            user_id="demo", ts=datetime(2026, 12, 1, 13, 0).isoformat(),
            weekday=1, meal="lunch", kind="chat", intent="explain"))
        db.commit()
    finally:
        db.close()
    body = client.get("/api/profile/learned").json()
    assert body["event_count"] > 50
    assert any(p["kind"] == "dinner_out_habit"
               for p in body["patterns"])


def test_real_user_untouched_by_judge_seed():
    r = client.post("/api/auth/register",
                    json={"username": "realjudge1",
                          "password": "secret123",
                          "name": "Real User"})
    assert r.status_code == 200, r.text
    h = {"Authorization": f"Bearer {r.json()['token']}"}
    profile = client.get("/api/profile", headers=h).json()
    assert profile["name"] == "Real User"
    assert profile["username"] == "realjudge1"
    learned = client.get("/api/profile/learned", headers=h).json()
    assert learned["patterns"] == []
    assert learned["event_count"] == 0
    assert learned["memory_report"] is None
    week = client.get("/api/week", headers=h).json()
    assert week["confirmed_spent"] == 0 and week["unconfirmed"] == 0
    assert client.get("/api/squad", headers=h).json() == []
    # Resetting a real user does not seed judge history either.
    client.post("/api/reset", headers=h)
    learned = client.get("/api/profile/learned", headers=h).json()
    assert learned["event_count"] == 0
