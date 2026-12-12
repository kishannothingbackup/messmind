"""Tests for the Learn & Adapt layer: pattern miner, engine
adjustments, event logging, learned API, demo seed, memory refresh.

Miner and engine tests are pure. API tests run against a throwaway
SQLite file with the model stubbed, same pattern as test_chat.py.
Each API test registers its own user so shared demo state cannot
leak in.
"""
import os
import sys
from datetime import datetime, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

DB = "/tmp/test_messmind_learning.db"
if os.path.exists(DB):
    os.remove(DB)
os.environ["DATABASE_URL"] = f"sqlite:///{DB}"

from app import learning, llm, seed_data, store  # noqa: E402
store._engine = None
store._Session = None

from fastapi.testclient import TestClient  # noqa: E402
from app.engine import decide  # noqa: E402
from app.main import app  # noqa: E402

client = TestClient(app)
_counter = [0]

# Wednesday 16 Dec 2026, lunch. The three Wednesdays before it:
NOW = datetime(2026, 12, 16, 13, 0)
WEDNESDAYS = [datetime(2026, 12, 9, 13, 0), datetime(2026, 12, 2, 13, 0),
              datetime(2026, 11, 25, 13, 0)]


def _ev(ts, kind="chat", intent="faster", weekday=2, meal="lunch",
        shop_id="cusat_restaurant", dish_name="Veg Meals", cost=80,
        travel_mins=3, heavy=False, veg=True):
    return {"ts": ts.isoformat(), "weekday": weekday, "meal": meal,
            "kind": kind, "intent": intent, "shop_id": shop_id,
            "shop_name": "CUSAT Restaurant", "dish_name": dish_name,
            "cost": cost, "travel_mins": travel_mins,
            "heavy": heavy, "veg": veg}


def _fresh_headers():
    _counter[0] += 1
    r = client.post("/api/auth/register",
                    json={"username": f"learn{_counter[0]}",
                          "password": "secret123",
                          "name": "Learn Tester"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


# ---------------------------------------------------------------- miner
def test_miner_wednesday_faster_three_weeks():
    events = [_ev(w) for w in WEDNESDAYS]
    patterns = learning.mine_patterns(events, NOW)
    fast = [p for p in patterns if p["kind"] == "prefers_fast"]
    assert len(fast) == 1, patterns  # narrower bucket suppresses broader
    p = fast[0]
    assert p["weekday"] == 2 and p["meal"] == "lunch"
    assert p["scope_label"] == "Wednesday lunch"
    assert p["evidence"] == 3
    assert p["strength"] > 0
    assert "3 of 3" in p["note"] and "Wednesday lunch" in p["note"]


def test_miner_below_threshold_no_pattern():
    events = [_ev(w) for w in WEDNESDAYS[:2]]
    assert learning.mine_patterns(events, NOW) == []
    # 3 chats but only 1 faster: rate below 0.6, no pattern either.
    events = [_ev(WEDNESDAYS[0]),
              _ev(WEDNESDAYS[1], intent="explain"),
              _ev(WEDNESDAYS[2], intent="budget")]
    kinds = {p["kind"] for p in learning.mine_patterns(events, NOW)}
    assert "prefers_fast" not in kinds


def test_miner_old_events_ignored_and_recency_weakens():
    old = [NOW - timedelta(days=63 + 7 * i) for i in range(3)]  # >8 weeks
    assert learning.mine_patterns([_ev(t) for t in old], NOW) == []
    fresh = learning.mine_patterns(
        [_ev(NOW - timedelta(days=7 * i)) for i in range(3)], NOW)
    stale = learning.mine_patterns(
        [_ev(NOW - timedelta(days=42 + 7 * i)) for i in range(3)], NOW)
    f = next(p for p in fresh if p["kind"] == "prefers_fast")
    s = next(p for p in stale if p["kind"] == "prefers_fast")
    assert s["strength"] < f["strength"]


def test_miner_shop_affinity_and_avoids_mess():
    events = [_ev(NOW - timedelta(days=d), kind="commit", intent=None,
                  shop_id="biriyani_souq", dish_name="Chicken Biriyani",
                  cost=100, travel_mins=6, heavy=True, veg=False)
              for d in (1, 3, 5)]
    patterns = learning.mine_patterns(events, NOW)
    aff = [p for p in patterns if p["kind"] == "shop_affinity"]
    assert len(aff) == 1
    assert aff[0]["shop_id"] == "biriyani_souq" and aff[0]["evidence"] == 3

    events = [_ev(w, kind="skip", intent=None, shop_id="mess",
                  dish_name="Rice, Sambar", cost=0, travel_mins=2)
              for w in WEDNESDAYS]
    patterns = learning.mine_patterns(events, NOW)
    avoids = [p for p in patterns if p["kind"] == "avoids_mess"]
    assert len(avoids) == 1
    assert avoids[0]["weekday"] == 2 and avoids[0]["meal"] == "lunch"
    assert "skipped the mess 3 times" in avoids[0]["note"]


def test_miner_dinner_out_habit():
    fridays = [datetime(2026, 12, 11, 19, 30), datetime(2026, 12, 4, 19, 30),
               datetime(2026, 11, 27, 19, 30)]
    events = [_ev(t, kind="commit", intent=None, weekday=4, meal="dinner",
                  shop_id="al_taza", dish_name="Normal Chicken Shawarma",
                  cost=155, travel_mins=20, veg=False) for t in fridays]
    patterns = learning.mine_patterns(events, NOW)
    habit = [p for p in patterns if p["kind"] == "dinner_out_habit"]
    assert len(habit) == 1
    assert habit[0]["weekday"] == 4 and habit[0]["typical_cost"] == 155


# ---------------------------------------------------------------- engine
def _two_shop_snapshot(learned):
    def shop(shop_id, name, walk, price):
        return {"id": shop_id, "name": name, "walk_mins": walk,
                "auto_mins": None, "prep_mins": 5,
                "open": {"lunch": [660, 930]},
                "menu": {"lunch": [
                    {"dish_id": shop_id + "_dish", "name": "Veg Meals",
                     "price": price, "veg": True, "fried": False,
                     "heavy": False, "protein": False}]}}
    return {
        "now": "2026-12-16T12:40:00",  # Wednesday lunch
        "user": {"weekly_allowance": 1500, "veg": False,
                 "no_deep_fried": False, "high_protein": False,
                 "next_class_at": None, "eating_mins": 15},
        "week": {"weekly_allowance": 1500, "confirmed_spent": 0,
                 "unconfirmed": 0, "days_left": 7},
        "history": [],
        "mess": {"available": False, "dishes": []},
        "squad": [], "blind": None,
        # Slow shop is much cheaper (Rs.20 vs Rs.180 at a Rs.214 cap),
        # so its price points beat the quick shop's walk points until
        # a learned prefers_fast pattern flips it. (Price points
        # saturate at half the cap since the LLM-ranker redesign, so
        # the quick shop must cost over half the cap for price to
        # matter at all in the fallback ranking.)
        "catalog": [shop("slow_place", "Slow Place", 14, 20),
                    shop("quick_place", "Quick Place", 3, 180)],
        "pings": {"slow_place": {"status": "open", "mins_ago": 5},
                  "quick_place": {"status": "open", "mins_ago": 5}},
        "habits": seed_data.WEEKDAY_HABITS,
        "skips": {},
        "learned": learned,
    }


def test_engine_learned_fast_flips_pick_and_notes_it():
    base = decide(_two_shop_snapshot([]))
    assert base["recommendation"]["shop_id"] == "slow_place"
    assert base["learned_notes"] == []

    pattern = {"kind": "prefers_fast", "weekday": 2, "meal": "lunch",
               "scope_label": "Wednesday lunch", "strength": 0.86,
               "evidence": 6, "shop_id": None,
               "note": "Learned: asked for quicker in 3 of 3 Wednesday "
                       "lunch chats."}
    d = decide(_two_shop_snapshot([pattern]))
    assert d["recommendation"]["shop_id"] == "quick_place"
    assert d["learned_notes"] == [pattern["note"]]
    # Learned notes live only in learned_notes — never duplicated
    # into reasons (frontend renders both).
    assert pattern["note"] not in d["recommendation"]["reasons"]
    assert "_learned_parts" not in d["recommendation"]
    assert all("_learned_parts" not in a for a in d["alternatives"])


def test_engine_hard_cap_beats_shop_affinity():
    snap = _two_shop_snapshot([{
        "kind": "shop_affinity", "weekday": None, "meal": None,
        "scope_label": "overall", "strength": 1.0, "evidence": 5,
        "shop_id": "slow_place",
        "note": "Learned: committed to Slow Place on 5 occasions."}])
    snap["catalog"][0]["menu"]["lunch"][0]["price"] = 500  # over the cap
    d = decide(snap)
    assert d["recommendation"]["shop_id"] == "quick_place"
    assert any(b["shop_id"] == "slow_place" and "over the" in b["why"]
               for b in d["blocked"])


# ---------------------------------------------------------------- API
def test_api_commit_and_chat_write_events(monkeypatch):
    monkeypatch.setattr(llm, "write_memory_report", lambda *a, **k: None)
    headers = _fresh_headers()

    from app.engine import resolve_meal
    meal, _ = resolve_meal(store.now_ist())
    dish = next(s for s in seed_data.EATERIES
                if s["id"] == "cusat_restaurant")["menu"][meal][0]
    r = client.post("/api/commit", headers=headers,
                    json={"shop_id": "cusat_restaurant",
                          "dish_id": dish["dish_id"]})
    assert r.status_code == 200, r.text

    monkeypatch.setattr(
        llm, "understand_chat",
        lambda *a, **k: {"intent": "faster", "slots": {}, "reply": "ok"})
    r = client.post("/api/chat", headers=headers,
                    json={"message": "quicker please"})
    assert r.status_code == 200, r.text

    r = client.get("/api/profile/learned", headers=headers)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["event_count"] == 2
    assert isinstance(body["patterns"], list)
    assert body["memory_report"] is None

    db = store.session()
    kinds = [(e.kind, e.intent) for e in
             db.query(store.LearningEvent).order_by(store.LearningEvent.id)]
    db.close()
    assert ("commit", None) in kinds
    assert ("chat", "faster") in kinds


def test_api_demo_seed_creates_wednesday_pattern(monkeypatch):
    monkeypatch.setattr(llm, "write_memory_report", lambda *a, **k: None)
    headers = _fresh_headers()
    r = client.post("/api/profile/learned/demo-seed", headers=headers)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["seeded"] == 6
    fast = [p for p in body["patterns"] if p["kind"] == "prefers_fast"]
    assert fast and fast[0]["weekday"] == 2 and fast[0]["meal"] == "lunch"

    r = client.post("/api/profile/learned/demo-seed", headers=headers)
    assert r.json()["seeded"] == 0  # idempotent guard


def test_api_delete_learned_resets(monkeypatch):
    monkeypatch.setattr(llm, "write_memory_report", lambda *a, **k: None)
    headers = _fresh_headers()
    client.post("/api/profile/learned/demo-seed", headers=headers)
    r = client.delete("/api/profile/learned", headers=headers)
    assert r.status_code == 200 and r.json() == {"ok": True}
    body = client.get("/api/profile/learned", headers=headers).json()
    assert body["event_count"] == 0
    assert body["patterns"] == []
    assert body["memory_report"] is None


def test_api_memory_report_refresh(monkeypatch):
    monkeypatch.setattr(llm, "write_memory_report",
                        lambda patterns, lines: "You like quick lunches.")
    headers = _fresh_headers()
    client.post("/api/profile/learned/demo-seed", headers=headers)
    body = client.get("/api/profile/learned", headers=headers).json()
    assert body["memory_report"] == "You like quick lunches."
    assert body["memory_updated_at"] is not None
