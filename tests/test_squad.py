"""Squad-by-username tests: no seeded friends, live caps from the
friend's own week, group cap in the snapshot/decision.

Each test registers its own users so shared demo state cannot leak
in. Runs against a throwaway SQLite file.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

DB = "/tmp/test_messmind_squad.db"
if os.path.exists(DB):
    os.remove(DB)
os.environ["DATABASE_URL"] = f"sqlite:///{DB}"

from app import engine, seed_data, store  # noqa: E402
store._engine = None
store._Session = None

from fastapi.testclient import TestClient  # noqa: E402
from app.main import app  # noqa: E402

client = TestClient(app)
_counter = [0]


def _register(name="Squad Tester"):
    _counter[0] += 1
    username = f"squad{_counter[0]}"
    r = client.post("/api/auth/register",
                    json={"username": username, "password": "secret123",
                          "name": name})
    assert r.status_code == 200, r.text
    body = r.json()
    return {"username": username, "id": body["user"]["id"],
            "headers": {"Authorization": f"Bearer {body['token']}"}}


def _set_week(user_id, allowance, veg=False):
    """Pin a user's week to start today so days_left is known (7)."""
    db = store.session()
    try:
        user = db.query(store.User).filter_by(id=user_id).first()
        user.weekly_allowance = allowance
        user.week_start = store.now_ist().date().isoformat()
        user.veg = veg
        db.commit()
    finally:
        db.close()


def _expected_live_cap(allowance):
    # Live cap is for the meal being decided: after 22:00 that is
    # tomorrow's breakfast, so days_left/weekday key off meal_dt
    # (anchor pinned to today by _set_week).
    now = store.now_ist()
    meal, _, meal_dt = engine.resolve_meal_slot(now)
    days_left = min(7, max(1, 7 - (meal_dt.date() - now.date()).days))
    return engine.meal_cap_numbers(allowance, days_left, meal_dt, meal,
                                   seed_data.WEEKDAY_HABITS,
                                   weekly_pool=True)["meal_cap"]


def test_new_user_squad_is_empty():
    me = _register()
    r = client.get("/api/squad", headers=me["headers"])
    assert r.status_code == 200, r.text
    assert r.json() == []          # no seeded Arjun/Rahul


def test_add_friend_by_username_happy_path():
    me, friend = _register("Me"), _register("Friend One")
    _set_week(friend["id"], 1400, veg=True)
    # Case/whitespace-insensitive lookup.
    r = client.post("/api/squad/friend", headers=me["headers"],
                    json={"username": f"  {friend['username'].upper()} "})
    assert r.status_code == 200, r.text
    member = r.json()
    assert member["name"] == "Friend One"
    assert member["username"] == friend["username"]
    assert member["linked"] is True and member["source"] == "live"
    assert member["veg"] is True
    assert member["cap"] == _expected_live_cap(1400)
    squad = client.get("/api/squad", headers=me["headers"]).json()
    assert [m["id"] for m in squad] == [member["id"]]


def test_add_friend_unknown_username_404():
    me = _register()
    r = client.post("/api/squad/friend", headers=me["headers"],
                    json={"username": "nobody_here"})
    assert r.status_code == 404
    assert r.json()["detail"] == "No MessMind account with that username"


def test_add_friend_self_400():
    me = _register()
    r = client.post("/api/squad/friend", headers=me["headers"],
                    json={"username": me["username"]})
    assert r.status_code == 400


def test_add_friend_duplicate_400():
    me, friend = _register(), _register()
    ok = client.post("/api/squad/friend", headers=me["headers"],
                     json={"username": friend["username"]})
    assert ok.status_code == 200, ok.text
    r = client.post("/api/squad/friend", headers=me["headers"],
                    json={"username": friend["username"]})
    assert r.status_code == 400
    assert r.json()["detail"] == "Already in your squad"


def test_live_cap_reflects_friend_week():
    me, friend = _register(), _register()
    _set_week(friend["id"], 700)
    client.post("/api/squad/friend", headers=me["headers"],
                json={"username": friend["username"]})
    cap1 = client.get("/api/squad", headers=me["headers"]).json()[0]["cap"]
    assert cap1 == _expected_live_cap(700)
    # Friend's allowance changes -> cap follows without re-adding.
    _set_week(friend["id"], 2100)
    cap2 = client.get("/api/squad", headers=me["headers"]).json()[0]["cap"]
    assert cap2 == _expected_live_cap(2100)
    assert cap2 > cap1


def test_delete_member_and_ownership():
    me, friend, other = _register(), _register(), _register()
    member = client.post("/api/squad/friend", headers=me["headers"],
                         json={"username": friend["username"]}).json()
    # Someone else cannot delete my member.
    r = client.delete(f"/api/squad/{member['id']}",
                      headers=other["headers"])
    assert r.status_code == 404
    r = client.delete(f"/api/squad/{member['id']}", headers=me["headers"])
    assert r.status_code == 200 and r.json() == {"ok": True}
    assert client.get("/api/squad", headers=me["headers"]).json() == []
    r = client.delete(f"/api/squad/{member['id']}", headers=me["headers"])
    assert r.status_code == 404


def test_snapshot_group_cap_uses_friend_live_cap():
    me, friend = _register("Me"), _register("Tight Friend")
    _set_week(me["id"], 7000)        # my own cap is generous
    _set_week(friend["id"], 350)     # friend's live cap is tight
    client.post("/api/squad/friend", headers=me["headers"],
                json={"username": friend["username"]})
    db = store.session()
    try:
        user = db.query(store.User).filter_by(id=me["id"]).first()
        snap = store.build_snapshot(db, user, store.now_ist())
    finally:
        db.close()
    assert len(snap["squad"]) == 1
    assert snap["squad"][0]["cap"] == _expected_live_cap(350)
    decision = engine.decide(snap)
    assert any("Tight Friend" in line and "tightest cap" in line
               for line in decision["trace"]), decision["trace"]


def test_empty_squad_decision_works():
    me = _register()
    _set_week(me["id"], 1400)
    r = client.get("/api/today", headers=me["headers"])
    assert r.status_code == 200, r.text
    decision = r.json()
    assert decision["recommendation"]
    assert any("Solo decision" in line for line in decision["trace"])


def test_manual_dated_member_still_works():
    me = _register()
    r = client.post("/api/squad", headers=me["headers"],
                    json={"name": "Manual Mate", "cap": 90,
                          "source": "dated", "veg": True})
    assert r.status_code == 200, r.text
    squad = client.get("/api/squad", headers=me["headers"]).json()
    assert len(squad) == 1
    assert squad[0]["name"] == "Manual Mate"
    assert squad[0]["cap"] == 90
    assert squad[0]["username"] is None and squad[0]["linked"] is False
    assert isinstance(squad[0]["id"], int)


def test_add_friend_legacy_email_key_still_works():
    """Pre-username accounts (email only) can still be added via the
    legacy {email} key; their member username is null."""
    me = _register()
    db = store.session()
    try:
        legacy = store.User(id="legacyfriend1", email="old@test.dev",
                            name="Old Timer")
        db.add(legacy)
        db.commit()
    finally:
        db.close()
    r = client.post("/api/squad/friend", headers=me["headers"],
                    json={"email": "OLD@test.dev"})
    assert r.status_code == 200, r.text
    assert r.json()["linked"] is True
    assert r.json()["username"] is None
