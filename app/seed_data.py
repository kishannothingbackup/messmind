"""MessMind seed data — eateries, mess timetable, weekday habits, demo scenarios.

PROVENANCE (Google Maps menu research, 12 Dec 2026 — full notes in
~/workspace/cusat-restaurants-gmaps-2026-12-12.md):
- Every price in the live catalog was read from the outlet's own
  Google Maps menu section or menu-card photo. Per-shop comments give
  the source and photo date. Combo dishes (bread + curry) are priced
  as the sum of their verified components and named with both parts.
- Hotel Sree Aryaas and Grill B are PERMANENTLY CLOSED on Maps and
  are not in the live catalog. Thaal Kitchen is excluded: its Maps
  menu prices could not be reliably transcribed, so nothing is
  guessed. Pathirakozhi (~2.5 km) is excluded as too far to walk;
  Navya Bake Shop is snacks-only, not a meal shop; Al Fouz Bakery
  has no readable prices. None of these are seeded.
- Walk times are estimates from map distance at 5 km/h + ~25% for
  real roads; auto times/fares are rough (Kalamassery traffic varies).
  Opening hours are the Maps closing times where known; opening
  times and meal windows are typical hours, marked per shop.
- The mess timetable is the real Sagar mess menu (photo, 12 Dec 2026).

# open: meal -> [open minute of day, close minute of day]. A missing meal
# means the shop does not serve it. speed: fast | medium | slow.
# A dish: veg, fried, heavy, protein are coarse observable tags only.
# Never invent nutrition scores.
"""


def _d(dish_id, name, price, veg, fried=False, heavy=False, protein=False):
    return {"dish_id": dish_id, "name": name, "price": price, "veg": veg,
            "fried": fried, "heavy": heavy, "protein": protein}


# ---------------------------------------------------------------- catalog
EATERIES = [
    {
        # CUSAT Restaurant — campus canteen, inside campus, ~0.3-0.6 km.
        # Prices VERIFIED: Google Maps menu-card photo, Jul 2026.
        # Closes 9:30 PM. Combos sum verified components
        # (chapathi Rs.8, porotta Rs.10, appam Rs.8, egg curry Rs.35,
        # chicken curry Rs.60, veg stew Rs.35, kadala Rs.25).
        "id": "cusat_restaurant", "name": "CUSAT Restaurant",
        "area": "Inside campus", "walk_mins": 3, "auto_mins": 3, "auto_cost": 0,
        "speed": "fast", "prep_mins": 6,
        "open": {"breakfast": [420, 630], "lunch": [660, 930], "dinner": [1050, 1290]},
        "menu": {
            "breakfast": [
                _d("cus_idli_kadala", "Idli + Kadala", 35, True, protein=True),
                _d("cus_dosa_kadala", "Dosa + Kadala", 35, True, protein=True),
                _d("cus_masala_dosa", "Masala Dosa", 45, True),
                _d("cus_ghee_roast", "Ghee Roast", 40, True, fried=True),
                _d("cus_appam_egg_curry", "Appam + Egg Curry", 43, False, protein=True),
                _d("cus_egg_dosa", "Egg Dosa", 45, False, protein=True),
            ],
            "lunch": [
                _d("cus_meals", "Meals", 45, True),
                _d("cus_chapathi_egg_curry", "Chapathi + Egg Curry", 43, False, protein=True),
                _d("cus_appam_veg_stew", "Appam + Veg Stew", 43, True),
                _d("cus_porotta_chicken_curry", "Porotta + Chicken Curry", 70, False, protein=True),
                _d("cus_chicken_biriyani", "Chicken Biriyani", 100, False, heavy=True, protein=True),
                _d("cus_veg_biriyani", "Veg Biriyani", 80, True, heavy=True),
                _d("cus_egg_biriyani", "Egg Biriyani", 80, False, heavy=True, protein=True),
                _d("cus_veg_fried_rice", "Veg Fried Rice", 90, True, fried=True),
                _d("cus_egg_fried_rice", "Egg Fried Rice", 100, False, fried=True, protein=True),
                _d("cus_chicken_fried_rice", "Chicken Fried Rice", 110, False, fried=True, protein=True),
                _d("cus_chicken_noodles", "Chicken Noodles", 110, False, protein=True),
                _d("cus_paneer_chapathi", "Paneer Butter Masala + Chapathi", 118, True, heavy=True, protein=True),
                _d("cus_chilli_chicken_porotta", "Chilli Chicken + Porotta", 130, False, fried=True, protein=True),
                _d("cus_butter_chicken_porotta", "Butter Chicken + Porotta", 140, False, heavy=True, protein=True),
            ],
            "dinner": [
                _d("cus_chapathi_kadala_d", "Chapathi + Kadala", 33, True, protein=True),
                _d("cus_chapathi_egg_curry_d", "Chapathi + Egg Curry", 43, False, protein=True),
                _d("cus_appam_veg_stew_d", "Appam + Veg Stew", 43, True),
                _d("cus_porotta_chicken_curry_d", "Porotta + Chicken Curry", 70, False, protein=True),
                _d("cus_masala_dosa_d", "Masala Dosa", 45, True),
                _d("cus_ghee_roast_d", "Ghee Roast", 40, True, fried=True),
                _d("cus_chicken_biriyani_d", "Chicken Biriyani", 100, False, heavy=True, protein=True),
                _d("cus_veg_biriyani_d", "Veg Biriyani", 80, True, heavy=True),
                _d("cus_egg_fried_rice_d", "Egg Fried Rice", 100, False, fried=True, protein=True),
                _d("cus_chicken_noodles_d", "Chicken Noodles", 110, False, protein=True),
                _d("cus_dal_fry_chapathi_d", "Dal Fry + Chapathi", 58, True, protein=True),
            ],
        },
    },
    {
        # CAFE CUSAT — campus, ~0.5-0.8 km. Prices VERIFIED: Google Maps
        # menu-card photo, Mar 2025 (older photo — recheck on foot when
        # convenient). Open 8 AM-10 PM. Combos sum verified components
        # (breads Rs.10, egg curry/kadala/green peas Rs.25).
        "id": "cafe_cusat", "name": "CAFE CUSAT",
        "area": "Inside campus", "walk_mins": 8, "auto_mins": 4, "auto_cost": 0,
        "speed": "medium", "prep_mins": 8,
        "open": {"breakfast": [480, 630], "lunch": [660, 930], "dinner": [1050, 1320]},
        "menu": {
            "breakfast": [
                _d("cafe_dosa_kadala", "Dosa + Kadala", 35, True, protein=True),
                _d("cafe_appam_green_peas", "Appam + Green Peas", 35, True, protein=True),
                _d("cafe_idli_kadala", "Idli + Kadala", 35, True, protein=True),
                _d("cafe_masala_dosa", "Masala Dosa", 40, True),
                _d("cafe_ghee_roast", "Ghee Roast", 30, True, fried=True),
                _d("cafe_egg_dosa", "Egg Dosa", 26, False, protein=True),
                _d("cafe_puri_masala", "Puri-Masala", 41, True, fried=True),
            ],
            "lunch": [
                _d("cafe_meals", "Meals", 40, True),
                _d("cafe_porotta_egg_curry", "Porotta + Egg Curry", 35, False, protein=True),
                _d("cafe_dosa_kadala_l", "Dosa + Kadala", 35, True, protein=True),
                _d("cafe_chicken_biriyani", "Chicken Biriyani", 80, False, heavy=True, protein=True),
                _d("cafe_veg_fried_rice", "Veg Fried Rice", 80, True, fried=True),
                _d("cafe_egg_fried_rice", "Egg Fried Rice", 100, False, fried=True, protein=True),
                _d("cafe_chicken_fried_rice", "Chicken Fried Rice", 120, False, fried=True, protein=True),
                _d("cafe_egg_noodles", "Egg Noodles", 90, False, protein=True),
                _d("cafe_veg_noodles", "Veg Noodles", 80, True),
                _d("cafe_chicken_noodles", "Chicken Noodles", 120, False, protein=True),
                _d("cafe_kothu_porotta_chicken", "Kothu Porotta Chicken", 100, False, fried=True, protein=True),
                _d("cafe_chilli_chicken_porotta", "Chilli Chicken + Porotta", 110, False, fried=True, protein=True),
            ],
            "dinner": [
                _d("cafe_porotta_egg_curry_d", "Porotta + Egg Curry", 35, False, protein=True),
                _d("cafe_appam_green_peas_d", "Appam + Green Peas", 35, True, protein=True),
                _d("cafe_dosa_kadala_d", "Dosa + Kadala", 35, True, protein=True),
                _d("cafe_masala_dosa_d", "Masala Dosa", 40, True),
                _d("cafe_chicken_biriyani_d", "Chicken Biriyani", 80, False, heavy=True, protein=True),
                _d("cafe_kothu_porotta_egg_d", "Kothu Porotta Egg", 80, False, fried=True, protein=True),
                _d("cafe_chilli_gobi_porotta_d", "Chilli Gobi + Porotta", 80, True, fried=True),
                _d("cafe_gobi_manchurian_porotta_d", "Gobi Manchurian + Porotta", 80, True, fried=True),
            ],
        },
    },
    {
        # Biriyani Souq — opposite Dream Valley, ~0.5 km. Prices
        # VERIFIED: Google Maps menu photo, Dec 2026. Hours not shown
        # on Maps, so lunch only (dinner unverified).
        "id": "biriyani_souq", "name": "Biriyani Souq",
        "area": "Opposite Dream Valley, CUSAT", "walk_mins": 6, "auto_mins": 4, "auto_cost": 20,
        "speed": "medium", "prep_mins": 12,
        "open": {"lunch": [690, 930]},
        "menu": {
            "lunch": [
                _d("souq_chicken_biriyani", "Chicken Biriyani", 120, False, heavy=True, protein=True),
                _d("souq_beef_biriyani", "Beef Biriyani", 140, False, heavy=True, protein=True),
                _d("souq_payyoli_biriyani", "Payyoli Chicken Fry Biriyani", 160, False, fried=True, heavy=True, protein=True),
            ],
        },
    },
    {
        # Kismath Restaurant — CUSAT Junction, ~0.2-0.4 km. Prices
        # VERIFIED: Google Maps menu section, read 12 Dec 2026.
        # Closes 10 PM. Breads (Rs.15) have no verified curry prices to
        # pair with, so only standalone rice/biriyani dishes are seeded.
        "id": "kismath", "name": "Kismath Restaurant",
        "area": "CUSAT Junction", "walk_mins": 5, "auto_mins": 4, "auto_cost": 20,
        "speed": "medium", "prep_mins": 10,
        "open": {"lunch": [660, 960], "dinner": [1050, 1320]},
        "menu": {
            "lunch": [
                _d("kis_ghee_rice", "Ghee Rice", 110, True),
                _d("kis_veg_biriyani", "Veg Biriyani", 150, True, heavy=True),
                _d("kis_chicken_biriyani", "Chicken Biriyani", 160, False, heavy=True, protein=True),
                _d("kis_beef_biriyani", "Beef Biriyani", 160, False, heavy=True, protein=True),
                _d("kis_fish_biriyani", "Fish Biriyani", 180, False, heavy=True, protein=True),
            ],
            "dinner": [
                _d("kis_ghee_rice_d", "Ghee Rice", 110, True),
                _d("kis_veg_biriyani_d", "Veg Biriyani", 150, True, heavy=True),
                _d("kis_chicken_biriyani_d", "Chicken Biriyani", 160, False, heavy=True, protein=True),
                _d("kis_beef_biriyani_d", "Beef Biriyani", 160, False, heavy=True, protein=True),
                _d("kis_fish_biriyani_d", "Fish Biriyani", 180, False, heavy=True, protein=True),
            ],
        },
    },
    {
        # Falafil Dubai — CUSAT Junction, ~0.5 km. Prices VERIFIED:
        # Google Maps menu photo, read 12 Dec 2026. Closes 10:30 PM.
        # Only breakfast items are itemised (Rs.10 each); wraps are a
        # Rs.80-150 range with no per-item price, so breakfast only.
        "id": "falafil_dubai", "name": "Falafil Dubai",
        "area": "CUSAT Junction", "walk_mins": 7, "auto_mins": 4, "auto_cost": 20,
        "speed": "fast", "prep_mins": 6,
        "open": {"breakfast": [420, 630]},
        "menu": {
            "breakfast": [
                _d("fal_dosa", "Dosa", 10, True),
                _d("fal_appam", "Appam", 10, True),
                _d("fal_idli", "Idli", 10, True),
                _d("fal_puttu", "Puttu", 10, True),
            ],
        },
    },
    {
        # Le Hayat — Alfiya Nagar, ~0.5-0.7 km. Prices VERIFIED: Google
        # Maps menu-board photo, read 12 Dec 2026. Closes 12 AM;
        # opening time not shown, typical biriyani hours assumed.
        "id": "le_hayat", "name": "Le Hayat",
        "area": "Alfiya Nagar", "walk_mins": 9, "auto_mins": 4, "auto_cost": 20,
        "speed": "medium", "prep_mins": 10,
        "open": {"lunch": [690, 960], "dinner": [1050, 1440]},
        "menu": {
            "lunch": [
                _d("hayat_chicken_biriyani", "Chicken Biriyani", 120, False, heavy=True, protein=True),
                _d("hayat_beef_biriyani", "Beef Biriyani", 140, False, heavy=True, protein=True),
            ],
            "dinner": [
                _d("hayat_chicken_biriyani_d", "Chicken Biriyani", 120, False, heavy=True, protein=True),
                _d("hayat_beef_biriyani_d", "Beef Biriyani", 140, False, heavy=True, protein=True),
            ],
        },
    },
    {
        # Al Taza — Kalamassery, ~0.8-1.0 km. Prices VERIFIED: Google
        # Maps menu section, read 12 Dec 2026. Closes 12 AM. Only the
        # four verified shawarmas are seeded (older roll/plate items
        # dropped as unverified on Maps).
        "id": "al_taza", "name": "Al Taza",
        "area": "Kalamassery", "walk_mins": 12, "auto_mins": 5, "auto_cost": 25,
        "speed": "medium", "prep_mins": 10,
        "open": {"lunch": [690, 960], "dinner": [1050, 1440]},
        "menu": {
            "lunch": [
                _d("taza_chicken_shawarma", "Chicken Shawarma", 155, False, protein=True),
                _d("taza_beef_shawarma", "Beef Shawarma", 180, False, protein=True),
                _d("taza_special_shawarma", "Special Shawarma", 200, False, protein=True),
                _d("taza_al_taza_shawarma", "Al Taza Shawarma", 230, False, protein=True),
            ],
            "dinner": [
                _d("taza_chicken_shawarma_d", "Chicken Shawarma", 155, False, protein=True),
                _d("taza_beef_shawarma_d", "Beef Shawarma", 180, False, protein=True),
                _d("taza_special_shawarma_d", "Special Shawarma", 200, False, protein=True),
                _d("taza_al_taza_shawarma_d", "Al Taza Shawarma", 230, False, protein=True),
            ],
        },
    },
    {
        # Pallath Restaurant — HMT Road, ~1.2 km. Prices VERIFIED:
        # Google Maps menu section, read 12 Dec 2026. Closes 12 AM.
        "id": "pallath", "name": "Pallath Restaurant",
        "area": "HMT Road, Kalamassery", "walk_mins": 16, "auto_mins": 7, "auto_cost": 30,
        "speed": "medium", "prep_mins": 12,
        "open": {"lunch": [690, 960], "dinner": [1050, 1440]},
        "menu": {
            "lunch": [
                _d("pal_meals", "Meals", 105, True),
                _d("pal_single_biryani", "Single Biryani", 150, False, heavy=True, protein=True),
                _d("pal_meals_fish", "Meals With Fish", 175, False, protein=True),
                _d("pal_kappa_beef", "Kappa Beef", 190, False, heavy=True, protein=True),
                _d("pal_egg_biriyani", "Egg Biryani", 195, False, heavy=True, protein=True),
                _d("pal_beef_biriyani", "Beef Biryani", 240, False, heavy=True, protein=True),
                _d("pal_chicken_biriyani", "Chicken Biryani", 240, False, heavy=True, protein=True),
            ],
            "dinner": [
                _d("pal_single_biryani_d", "Single Biryani", 150, False, heavy=True, protein=True),
                _d("pal_kappa_beef_d", "Kappa Beef", 190, False, heavy=True, protein=True),
                _d("pal_egg_biriyani_d", "Egg Biryani", 195, False, heavy=True, protein=True),
                _d("pal_beef_biriyani_d", "Beef Biryani", 240, False, heavy=True, protein=True),
                _d("pal_chicken_biriyani_d", "Chicken Biryani", 240, False, heavy=True, protein=True),
            ],
        },
    },
    {
        # Dindigul Thalappakatti — Palarivattom, ~1.5-2 km. Prices
        # VERIFIED: Google Maps menu section, read 12 Dec 2026 (only
        # these two items were transcribed). Closes 11 PM.
        "id": "thalappakatti", "name": "Dindigul Thalappakatti",
        "area": "Palarivattom", "walk_mins": 20, "auto_mins": 6, "auto_cost": 30,
        "speed": "medium", "prep_mins": 12,
        "open": {"lunch": [660, 960], "dinner": [1050, 1380]},
        "menu": {
            "lunch": [
                _d("tpk_chicken_biriyani", "Chicken Biryani", 290, False, heavy=True, protein=True),
                _d("tpk_mutton_biriyani", "Mutton Biryani", 390, False, heavy=True, protein=True),
            ],
            "dinner": [
                _d("tpk_chicken_biriyani_d", "Chicken Biryani", 290, False, heavy=True, protein=True),
                _d("tpk_mutton_biriyani_d", "Mutton Biryani", 390, False, heavy=True, protein=True),
            ],
        },
    },
]

# ---------------------------------------------------------------- mess timetable
# REAL MENU — Sagar mess menu photo, 12 Dec 2026 (Kishan). Serving
# times: breakfast 8:00-8:40, lunch 12:10-12:40 (main campus
# 1:10-1:45; Sat/Sun lunch 1:00-1:45), dinner 7:45-8:30.
# weekday (0=Mon) -> meal -> dishes. Mess is a Rs.0 eatery, 2 min walk.
# Flags are honest readings of the dish names: biriyani/majboos/ghee
# rice + chicken curry/sadhya/Sunday lunch = heavy; chicken fry, fish
# fry and chilli gobi = fried; egg burji = non-veg but neither.
MESS_TIMETABLE = {
    0: {  # Monday
        "breakfast": [{"name": "Uppumavu + robust + Boost/tea", "veg": True, "fried": False, "heavy": False}],
        "lunch": [{"name": "Meals + egg burji + sambar", "veg": False, "fried": False, "heavy": False}],
        "dinner": [{"name": "Chicken biriyani", "veg": False, "fried": False, "heavy": True}],
    },
    1: {  # Tuesday
        "breakfast": [{"name": "Puttu + kadala/cherupayar + tea", "veg": True, "fried": False, "heavy": False}],
        "lunch": [{"name": "Meals + parippu curry + chicken fry", "veg": False, "fried": True, "heavy": False}],
        "dinner": [{"name": "Appam/idiyappam + green peas + kattan", "veg": True, "fried": False, "heavy": False}],
    },
    2: {  # Wednesday
        "breakfast": [{"name": "Dosa + chutney/sambar + tea", "veg": True, "fried": False, "heavy": False}],
        "lunch": [{"name": "Meals + veg curry + kaaya thoran", "veg": True, "fried": False, "heavy": False}],
        "dinner": [{"name": "Ghee rice + chicken curry", "veg": False, "fried": False, "heavy": True}],
    },
    3: {  # Thursday
        "breakfast": [{"name": "Puttu + kadala/cherupayar + tea", "veg": True, "fried": False, "heavy": False}],
        "lunch": [{"name": "Meals + soya bean + moru curry", "veg": True, "fried": False, "heavy": False}],
        "dinner": [{"name": "Chicken majboos + mayonnaise", "veg": False, "fried": False, "heavy": True}],
    },
    4: {  # Friday
        "breakfast": [{"name": "Uppumavu + robust + tea/coffee", "veg": True, "fried": False, "heavy": False}],
        "lunch": [{"name": "Meals + fish fry + veg curry", "veg": False, "fried": True, "heavy": False}],
        "dinner": [{"name": "Porotta + chilli gobi + black tea", "veg": True, "fried": True, "heavy": False}],
    },
    5: {  # Saturday
        "breakfast": [{"name": "Idli + sambar/chutney + tea", "veg": True, "fried": False, "heavy": False}],
        "lunch": [{"name": "Sadhya + payasam", "veg": True, "fried": False, "heavy": True}],
        "dinner": [{"name": "Chapati + kadala/stew + black tea", "veg": True, "fried": False, "heavy": False}],
    },
    6: {  # Sunday
        "breakfast": [{"name": "Bread + jam/Milkmaid + tea", "veg": True, "fried": False, "heavy": False}],
        "lunch": [{"name": "Ghee rice + beef/chicken curry + raita", "veg": False, "fried": False, "heavy": True}],
        "dinner": [{"name": "Kanji + payar + chammanthi", "veg": True, "fried": False, "heavy": False}],
    },
}

# ---------------------------------------------------------------- weekday habits (seeded)
# Which meals are usually eaten OUT, and the typical spend — priced
# from the verified catalog (12 Dec 2026): Monday/Thursday dinner-out
# is usually a Rs.100 chicken biriyani (CUSAT Restaurant; CAFE CUSAT
# is Rs.80); Friday/Saturday dinner-out is usually Al Taza chicken
# shawarma (Rs.155); Saturday lunch-out is usually a ~Rs.100 biriyani.
# The LLM layer is meant to learn these from real meal history; seeds are
# the starting point and are shown as such.
WEEKDAY_HABITS = {
    "monday": {"dinner_out": True, "dinner_typical": 100, "lunch_out": False, "lunch_typical": 0},
    "tuesday": {"dinner_out": False, "dinner_typical": 0, "lunch_out": False, "lunch_typical": 0},
    "wednesday": {"dinner_out": False, "dinner_typical": 0, "lunch_out": False, "lunch_typical": 0},
    "thursday": {"dinner_out": True, "dinner_typical": 100, "lunch_out": False, "lunch_typical": 0},
    "friday": {"dinner_out": True, "dinner_typical": 155, "lunch_out": False, "lunch_typical": 0},
    "saturday": {"dinner_out": True, "dinner_typical": 155, "lunch_out": True, "lunch_typical": 100},
    "sunday": {"dinner_out": False, "dinner_typical": 0, "lunch_out": False, "lunch_typical": 0},
}

# ---------------------------------------------------------------- demo scenarios (context-shift simulator)
# now: simulated clock. week_start: Monday of that week. confirmed /
# unconfirmed are rupees spent this week. history: recent meals.
# Re-derived 11 Dec 2026 from the real catalog:
# Monday safe burn Rs.107, dinner reserve Rs.100 -> meal cap Rs.7.
# Clock is Monday breakfast (8:20): with the real Sagar menu, Monday
# lunch is egg burji, which the scenario's veg squad member vetoes, so
# lunch honestly has no fitting pick at a Rs.7 cap. Breakfast keeps
# every number above identical and the mess pick real.
# Thursday Rs.190 left, safe Rs.47, dinner reserve Rs.100 no longer fits.
# Wednesday rush cap Rs.84, class at 1:50 (25 mins): only the campus
# canteen fits, tight with 1 min to spare; everything else is late
# or over the group cap. (Sree Aryaas, the old rush pick, is
# permanently closed — removed from the catalog 12 Dec 2026.)
SCENARIOS = {
    "monday": {
        "label": "Monday Fresh",
        "now": "2026-12-14T08:20:00",
        "week_start": "2026-12-14",
        "weekly_allowance": 750,
        "confirmed_spent": 0,
        "pending_commits": [],
        "history": [],
        "next_class_at": "2026-12-14T14:00:00",
        "squad": [
            {"name": "Rahul", "cap": 120, "source": "live", "set_days_ago": 0, "veg": False, "no_deep_fried": False},
            {"name": "Arjun", "cap": 80, "source": "dated", "set_days_ago": 4, "veg": True, "no_deep_fried": False},
        ],
        "pings": {"cusat_restaurant": {"status": "open", "mins_ago": 64}},
    },
    "thursday": {
        "label": "Thursday Tight + Cooldown",
        "now": "2026-12-17T12:40:00",
        "week_start": "2026-12-14",
        "weekly_allowance": 750,
        "confirmed_spent": 460,
        "pending_commits": [{"shop_id": "cusat_restaurant", "dish_id": "cus_chicken_biriyani", "amount": 100}],
        "history": [
            {"date": "2026-12-15", "meal": "lunch", "heavy": True, "cost": 240, "shop_id": "pallath"},
            {"date": "2026-12-16", "meal": "dinner", "heavy": True, "cost": 290, "shop_id": "thalappakatti"},
        ],
        "next_class_at": "2026-12-17T14:00:00",
        "squad": [
            {"name": "Rahul", "cap": 120, "source": "live", "set_days_ago": 0, "veg": False, "no_deep_fried": False},
            {"name": "Arjun", "cap": 80, "source": "dated", "set_days_ago": 4, "veg": True, "no_deep_fried": False},
        ],
        "pings": {"cusat_restaurant": {"status": "open", "mins_ago": 64}},
    },
    "rush": {
        "label": "1:25 PM Rush",
        "now": "2026-12-16T13:25:00",
        "week_start": "2026-12-14",
        "weekly_allowance": 750,
        "confirmed_spent": 330,
        "pending_commits": [],
        "history": [
            {"date": "2026-12-15", "meal": "lunch", "heavy": True, "cost": 240, "shop_id": "pallath"},
        ],
        "next_class_at": "2026-12-16T13:50:00",
        "squad": [
            {"name": "Rahul", "cap": 120, "source": "live", "set_days_ago": 0, "veg": False, "no_deep_fried": False},
            {"name": "Arjun", "cap": 80, "source": "dated", "set_days_ago": 4, "veg": True, "no_deep_fried": False},
        ],
        "pings": {},
    },
}

# No DEFAULT_SQUAD: real users start with an empty squad and add
# friends by registered username. Scenario squads above are demo states.
