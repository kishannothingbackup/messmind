"""LLM ranker inside deterministic guardrails (12 Dec 2026).

The model is stubbed: these tests prove a valid ranking is respected,
a hallucinated hero falls back, a dead model falls back labelled,
diversity/mess guarantees hold, price saturation + repeat penalty
stop the fallback crowning the cheapest combo daily, and validated
rankings are cached (and invalidated) instead of re-calling the model.
"""
import os
import sys
import uuid
from collections import Counter
from datetime import datetime

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

DB = "/tmp/test_messmind_ranking.db"
if os.path.exists(DB):
    os.remove(DB)
os.environ["DATABASE_URL"] = f"sqlite:///{DB}"

from app import llm, ranking, store  # noqa: E402
store._engine = None
store._Session = None

from fastapi.testclient import TestClient  # noqa: E402
from app.engine import decide  # noqa: E402
from app.main import app  # noqa: E402
from app.seed_data import EATERIES, MESS_TIMETABLE, WEEKDAY_HABITS  # noqa: E402

client = TestClient(app)
WED_LUNCH = "2026-12-16T13:00:00"


def _headers():
    username = "rank_" + uuid.uuid4().hex[:10]
    r = client.post("/api/auth/register",
                    json={"username": username, "password": "secret1"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _snap(now=WED_LUNCH, history=None, catalog=None, user=None):
    dt = datetime.fromisoformat(now)
    from app.engine import resolve_meal
    meal, _ = resolve_meal(dt)
    return {
        "now": now,
        "user": {"veg": False, "no_deep_fried": False,
                 "high_protein": False, "eating_mins": 15, **(user or {})},
        "week": {"weekly_allowance": 1000, "confirmed_spent": 0,
                 "unconfirmed": 0, "days_left": 5},
        "history": history or [],
        "mess": {"available": True,
                 "dishes": MESS_TIMETABLE[dt.weekday()][meal]},
        "squad": [], "blind": None,
        "catalog": EATERIES if catalog is None else catalog,
        "pings": {}, "habits": WEEKDAY_HABITS, "skips": {},
        "learned": [], "weekly_pool": True,
    }


# ---------------------------------------------------------------- unit
def test_validate_ranking_drops_dupes_and_bad_alternatives():
    raw = {"ranked": [{"dish_id": "a", "reason": "good"},
                      {"dish_id": "a", "reason": "dupe"},
                      {"dish_id": "invented", "reason": "hallucinated"},
                      {"dish_id": "b", "reason": "also good"}],
           "mess_note": "mess is plain today"}
    out = ranking.validate_ranking(raw, {"a", "b", "mess_lunch"})
    assert [r["dish_id"] for r in out["ranked"]] == ["a", "b"]
    assert out["mess_note"] == "mess is plain today"


def test_validate_ranking_hallucinated_hero_rejected():
    raw = {"ranked": [{"dish_id": "invented", "reason": "trust me"},
                      {"dish_id": "a", "reason": "real"}]}
    assert ranking.validate_ranking(raw, {"a"}) is None
    assert ranking.validate_ranking(None, {"a"}) is None
    assert ranking.validate_ranking({"ranked": []}, {"a"}) is None
    assert ranking.validate_ranking("a", {"a"}) is None


def test_prefilter_always_includes_mess_cheapest_and_treat():
    pool = [{"dish_id": f"d{i}", "shop_id": f"s{i}", "type": "outside",
             "landed_cost": 50 + i, "score": 100 - i} for i in range(20)]
    pool.append({"dish_id": "mess_lunch", "shop_id": "mess",
                 "type": "mess", "landed_cost": 0, "score": 65})
    pool.append({"dish_id": "cheapest", "shop_id": "cheap",
                 "type": "outside", "landed_cost": 17, "score": 10})
    pool.append({"dish_id": "treat", "shop_id": "fancy",
                 "type": "outside", "landed_cost": 290, "score": 5})
    short = ranking.prefilter_candidates(pool, limit=14)
    ids = {c["dish_id"] for c in short}
    assert len(short) == 14
    assert {"mess_lunch", "cheapest", "treat"} <= ids


def test_diversify_caps_shop_and_keeps_mess_and_cheapest():
    ordered = [
        {"dish_id": "a1", "shop_id": "a", "type": "outside", "landed_cost": 50},
        {"dish_id": "a2", "shop_id": "a", "type": "outside", "landed_cost": 60},
        {"dish_id": "a3", "shop_id": "a", "type": "outside", "landed_cost": 17},
        {"dish_id": "b1", "shop_id": "b", "type": "outside", "landed_cost": 70},
        {"dish_id": "mess_lunch", "shop_id": "mess", "type": "mess",
         "landed_cost": 0},
    ]
    kept = ranking.diversify_alternatives(ordered, hero={"dish_id": "hero"})
    ids = [c["dish_id"] for c in kept]
    assert Counter(c["shop_id"] for c in kept)["a"] <= 2
    assert "mess_lunch" in ids       # mess always present
    assert "a3" in ids               # cheapest outside retained


def test_price_saturation_fallback_not_always_cheapest():
    # Cap Rs.300: both dishes are under half the cap, so price points
    # are equal (saturated) and the protein dish wins on flags even
    # though it costs nearly 4x the cheapest. Before saturation the
    # Rs.33 dish's price points buried it.
    shop = [{
        "id": "canteen", "name": "Canteen", "walk_mins": 3,
        "auto_mins": None, "prep_mins": 5, "open": {"lunch": [660, 930]},
        "menu": {"lunch": [
            {"dish_id": "plain", "name": "Plain Combo", "price": 33,
             "veg": True, "fried": False, "heavy": False, "protein": False},
            {"dish_id": "protein", "name": "Chicken Meals", "price": 120,
             "veg": False, "fried": False, "heavy": False, "protein": True},
        ]},
    }]
    d = decide(_snap(catalog=shop, user={"high_protein": True}))
    assert d["group"]["cap"] == 300
    assert d["recommendation"]["dish_id"] == "protein"
    assert d["recommendation"]["landed_cost"] == 120


def test_repeat_penalty_fallback_rotates_off_yesterdays_pick():
    history = [{"date": "2026-12-11", "meal": "dinner", "heavy": False,
                "cost": 33, "shop_id": "cusat_restaurant",
                "dish": "Chapathi + Kadala"}]
    d = decide(_snap("2026-12-12T20:00:00", history=history))
    assert d["recommendation"]["dish"] != "Chapathi + Kadala"


def test_benchmark_uses_deterministic_fallback():
    from app import benchmark as bench
    result = bench.run(live_llm=False)
    assert result["engine"]["failures"] == 0
    assert "deterministic fallback" in result["ranking_mode"]


# ---------------------------------------------------------------- API
def test_ai_ranking_respected_with_diversity_and_mess(monkeypatch):
    seen = {}

    def fake_rank(context, candidates):
        seen["context"] = context
        seen["candidates"] = candidates
        treat = max(candidates, key=lambda c: c["landed_cost"])
        mess = next(c for c in candidates if c["type"] == "mess")
        return {"ranked": [
                    {"dish_id": treat["dish_id"],
                     "reason": "Healthy pool, so the treat is worth it."},
                    {"dish_id": mess["dish_id"],
                     "reason": "Mess is the Rs.0 fallback."}],
                "mess_note": "Mess is plain today, and the pool can afford out."}

    monkeypatch.setattr(llm, "rank_candidates", fake_rank)
    r = client.get("/api/today", params={"at": WED_LUNCH},
                   headers=_headers())
    assert r.status_code == 200, r.text
    d = r.json()
    treat = max(seen["candidates"], key=lambda c: c["landed_cost"])
    assert d["ranking_source"] == "ai"
    assert d["recommendation"]["dish_id"] == treat["dish_id"]
    # Price is the catalog's, whatever the model said.
    assert d["recommendation"]["landed_cost"] == treat["landed_cost"]
    assert d["recommendation"]["ai_reason"].startswith("Healthy pool")
    assert d["ai_reasons"][treat["dish_id"]].startswith("Healthy pool")
    assert d["mess_note"].startswith("Mess is plain")
    assert any(a["type"] == "mess" for a in d["alternatives"])
    assert max(Counter(a["shop_id"] for a in d["alternatives"]).values()) <= 2
    assert "_candidate_pool" not in d and "_rollover_note" not in d
    # Context carried the fuzzy stuff: history, budget, mess dish.
    assert seen["context"]["meal"] == "lunch"
    assert seen["context"]["mess_dish_today"]
    assert seen["context"]["budget"]["meal_cap_per_head"] == d["group"]["cap"]


def test_ai_reason_with_invented_price_is_dropped(monkeypatch):
    def fake_rank(context, candidates):
        hero = candidates[0]
        return {"ranked": [{"dish_id": hero["dish_id"],
                            "reason": "Only ₹999, a steal!"}],
                "mess_note": "Mess costs ₹500 today."}

    monkeypatch.setattr(llm, "rank_candidates", fake_rank)
    d = client.get("/api/today", params={"at": WED_LUNCH},
                   headers=_headers()).json()
    assert d["ranking_source"] == "ai"
    assert "ai_reason" not in d["recommendation"]
    assert d["ai_reasons"] == {}
    assert d["mess_note"] is None


def test_hallucinated_hero_falls_back_labelled(monkeypatch):
    monkeypatch.setattr(
        llm, "rank_candidates",
        lambda context, candidates: {
            "ranked": [{"dish_id": "ceylon_bake_house_special",
                        "reason": "famous place"}],
            "mess_note": "skip mess"})
    d = client.get("/api/today", params={"at": WED_LUNCH},
                   headers=_headers()).json()
    assert d["ranking_source"] == "fallback"
    assert d["ai_reasons"] == {} and d["mess_note"] is None
    assert d["recommendation"]["dish_id"] != "ceylon_bake_house_special"
    assert any("fallback" in t.lower() for t in d["trace"])


def test_model_down_and_model_raising_fall_back(monkeypatch):
    monkeypatch.setattr(llm, "rank_candidates",
                        lambda context, candidates: None)
    d = client.get("/api/today", params={"at": WED_LUNCH},
                   headers=_headers()).json()
    assert d["ranking_source"] == "fallback"
    assert d["recommendation"] is not None

    def boom(context, candidates):
        raise RuntimeError("rate limited")

    monkeypatch.setattr(llm, "rank_candidates", boom)
    d = client.get("/api/today", params={"at": WED_LUNCH},
                   headers=_headers()).json()
    assert d["ranking_source"] == "fallback"
    assert d["recommendation"] is not None


def test_scenario_never_calls_ranker(monkeypatch):
    calls = []
    monkeypatch.setattr(llm, "rank_candidates",
                        lambda context, candidates: calls.append(1))
    d = client.get("/api/today", params={"scenario": "monday"}).json()
    assert calls == []
    assert d["ranking_source"] == "fallback"
    assert d["budget"]["meal_cap"] == 7  # scenario numbers stable


def test_ranking_cached_and_invalidated_on_skip(monkeypatch):
    calls = []

    def fake_rank(context, candidates):
        calls.append(1)
        return {"ranked": [{"dish_id": candidates[0]["dish_id"],
                            "reason": "Good pick today."}],
                "mess_note": None}

    monkeypatch.setattr(llm, "rank_candidates", fake_rank)
    headers = _headers()
    first = client.get("/api/today", params={"at": WED_LUNCH},
                       headers=headers).json()
    second = client.get("/api/today", params={"at": WED_LUNCH},
                        headers=headers).json()
    assert first["ranking_source"] == second["ranking_source"] == "ai"
    assert len(calls) == 1  # reload served from cache
    assert any("cached" in t for t in second["trace"])

    # A skip invalidates: next load re-ranks instead of serving cache.
    r = client.post("/api/skip", json={"shop_id": "thalappakatti"},
                    headers=headers)
    assert r.status_code == 200, r.text
    third = client.get("/api/today", params={"at": WED_LUNCH},
                       headers=headers).json()
    assert third["ranking_source"] == "ai"
    assert len(calls) == 2
