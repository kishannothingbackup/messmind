"""Catalog sanity — live catalog is verified Google Maps prices only
(research 12 Dec 2026, ~/workspace/cusat-restaurants-gmaps-2026-12-12.md)."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.seed_data import EATERIES

BY_ID = {s["id"]: s for s in EATERIES}


def _price(shop_id, dish_id):
    for dishes in BY_ID[shop_id]["menu"].values():
        for d in dishes:
            if d["dish_id"] == dish_id:
                return d["price"]
    raise KeyError(dish_id)


def test_closed_and_unverified_shops_absent():
    # Sree Aryaas + Grill B permanently closed on Maps; Thaal prices
    # not reliably transcribed; Pathirakozhi too far; Navya snacks
    # only; Al Fouz no readable prices.
    for gone in ("sree_aryaas", "grill_b", "thaal", "pathirakozhi",
                 "navya_bake_shop", "al_fouz"):
        assert gone not in BY_ID


def test_no_estimate_or_approx_provenance_left():
    src = open(os.path.join(os.path.dirname(__file__), "..",
                            "app", "seed_data.py")).read()
    assert "ESTIMATE" not in src
    assert "APPROX" not in src


def test_ids_unique_and_prices_positive():
    assert len(BY_ID) == len(EATERIES)
    dish_ids = [d["dish_id"] for s in EATERIES
                for dishes in s["menu"].values() for d in dishes]
    assert len(dish_ids) == len(set(dish_ids))
    for s in EATERIES:
        for meal, dishes in s["menu"].items():
            assert meal in s["open"], (s["id"], meal)
            for d in dishes:
                assert d["price"] > 0, d


def test_verified_headline_prices():
    assert _price("cusat_restaurant", "cus_meals") == 45
    assert _price("cusat_restaurant", "cus_chicken_biriyani") == 100
    assert _price("cafe_cusat", "cafe_meals") == 40
    assert _price("cafe_cusat", "cafe_chicken_biriyani") == 80
    assert _price("biriyani_souq", "souq_chicken_biriyani") == 120
    assert _price("kismath", "kis_chicken_biriyani") == 160
    assert _price("al_taza", "taza_chicken_shawarma") == 155
    assert _price("pallath", "pal_egg_biriyani") == 195
    assert _price("le_hayat", "hayat_chicken_biriyani") == 120
    assert _price("thalappakatti", "tpk_chicken_biriyani") == 290
    assert _price("thalappakatti", "tpk_mutton_biriyani") == 390


def test_combo_prices_sum_verified_components():
    # CUSAT Restaurant: chapathi Rs.8 + egg curry Rs.35 = Rs.43;
    # porotta Rs.10 + chicken curry Rs.60 = Rs.70;
    # appam Rs.8 + veg stew Rs.35 = Rs.43.
    assert _price("cusat_restaurant", "cus_chapathi_egg_curry") == 8 + 35
    assert _price("cusat_restaurant", "cus_porotta_chicken_curry") == 10 + 60
    assert _price("cusat_restaurant", "cus_appam_veg_stew") == 8 + 35
    # CAFE CUSAT: dosa Rs.10 + kadala Rs.25 = Rs.35.
    assert _price("cafe_cusat", "cafe_dosa_kadala") == 10 + 25
