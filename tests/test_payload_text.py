"""Hero payload text hygiene (12 Dec 2026 screenshot).

The demo hero repeated itself: the learned note appeared in both
recommendation.reasons and learned_notes, with a doubled
"Learned: Learned:" prefix, on top of a long reasons list. The API
now owns the single prefix, learned notes live only in
learned_notes (capped at one), and reasons are deduped, ordered by
importance and capped at three.
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app import ranking  # noqa: E402


def _option(dish_id, shop_id, cost, reasons, learned_parts=None,
            type_="outside"):
    return {
        "type": type_, "shop_id": shop_id, "shop_name": shop_id.title(),
        "dish": dish_id.title(), "dish_id": dish_id,
        "landed_cost": cost, "travel_mins": 3, "travel_mode": "walk",
        "score": 80.0, "tight": False, "unverified": False,
        "veg": False, "fried": False, "heavy": False, "protein": False,
        "reasons": reasons, "_learned_parts": learned_parts or [],
    }


def _assert_payload_clean(decision):
    notes = decision["learned_notes"]
    assert len(notes) <= 1
    options = ([decision["recommendation"]]
               if decision.get("recommendation") else []) \
        + decision.get("alternatives", [])
    for option in options:
        assert len(option["reasons"]) <= 3, option
        assert not (set(option["reasons"]) & set(notes)), option
        assert len(option["reasons"]) == len(set(option["reasons"]))
    assert "Learned: Learned:" not in json.dumps(decision)


def test_normalize_learned_note_single_prefix():
    assert ranking.normalize_learned_note(
        "Learned: Learned: asked for quicker.") == \
        "Learned: asked for quicker."
    assert ranking.normalize_learned_note("asked for quicker.") == \
        "Learned: asked for quicker."
    assert ranking.normalize_learned_note("") == ""


def test_clean_reasons_priority_and_cap():
    reasons = [
        "veg", "light",
        "You saved Rs.373 earlier this week, so today's budget is bigger.",
        "You ate out last meal — mess balances the week",
        "Rs.0 extra — mess is serving now",
        "Learned: asked for quicker in 6 of 10 overall chats.",
        "Rs.0 extra — mess is serving now",
    ]
    assert ranking.clean_reasons(reasons) == [
        "Rs.0 extra — mess is serving now",
        "You ate out last meal — mess balances the week",
        "You saved Rs.373 earlier this week, so today's budget is bigger.",
    ]


def test_apply_ranking_payload_has_no_repeated_text():
    hero = _option(
        "mess_breakfast", "mess", 0,
        ["Rs.0 extra — mess is serving now",
         "One of the mess's better meals",
         "You ate out last meal — mess balances the week",
         "Saves Rs.43/head vs the cheapest outside option"],
        learned_parts=[
            (4.0, "Learned: Learned: asked for quicker in 6 of 10 "
                  "overall chats."),
            (9.0, "Learned: committed to the mess in 12 of 12 "
                  "Mondays commits."),
        ], type_="mess")
    alt = _option(
        "cus_meals", "cusat_restaurant", 45,
        ["Rs.45/head (walk)", "Fits comfortably — Rs.45 of your "
         "Rs.493 cap", "veg", "light",
         "Learned: committed to CUSAT Restaurant on 16 occasions."])
    decision = {
        "recommendation": None, "alternatives": [],
        "learned_notes": [], "trace": [],
        "_rollover_note": "You saved Rs.373 earlier this week, so "
                          "today's budget is bigger.",
    }
    validated = {"ranked": [
        {"dish_id": "mess_breakfast", "reason": "Free and close."},
        {"dish_id": "cus_meals", "reason": "Cheap outside option."}],
        "mess_note": None}
    ranking.apply_ranking(decision, [hero, alt], validated)

    _assert_payload_clean(decision)
    # Strongest learned contribution wins the single hero note.
    assert decision["learned_notes"] == [
        "Learned: committed to the mess in 12 of 12 Mondays commits."]
    assert decision["recommendation"]["reasons"] == [
        "Rs.0 extra — mess is serving now",
        "You ate out last meal — mess balances the week",
        "You saved Rs.373 earlier this week, so today's budget is bigger.",
    ]


def test_apply_fallback_payload_has_no_repeated_text():
    note = "Learned: asked for quicker in 6 of 10 overall chats."
    decision = {
        "recommendation": _option(
            "mess_breakfast", "mess", 0,
            ["Rs.0 extra — mess is serving now", note,
             "You ate out last meal — mess balances the week",
             "You saved Rs.373 earlier this week, so today's "
             "budget is bigger.", "One of the mess's better meals"],
            type_="mess"),
        "alternatives": [_option(
            "cus_meals", "cusat_restaurant", 45,
            ["Rs.45/head (walk)", "veg", "light", note])],
        "learned_notes": [note, "Learned: Learned: a second note."],
        "trace": [],
    }
    ranking.apply_fallback(decision, "test")
    _assert_payload_clean(decision)
    assert decision["learned_notes"] == [note]
