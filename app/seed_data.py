"""MessMind seed data — eateries, mess timetable, weekday habits, demo scenarios.

PROVENANCE (researched 11 Dec 2026, public listings only):
- VERIFIED prices carry their source in the comment above each shop.
- APPROX means the price comes from the chain's menu elsewhere or a
  review, not this outlet's own list — usable, but say so on a slide.
- ESTIMATE means no current public price was found; the figure is a
  conservative placeholder inside the listing's stated range. The
  CUSAT Restaurant menu is the only ESTIMATE block — verify on foot
  (2 min from the SOE gate) before presenting those prices as fact.
- Walk times are estimates from map distance at 5 km/h + ~25% for real
  roads; auto times are rough (Kalamassery traffic varies).
- The mess timetable is the real Sagar mess menu (photo, 12 Dec 2026).
- Shops with no verifiable prices at all (CAFE CUSAT, Pathirakozhi,
  Grill B, Navya Bake Shop, Al Fouz Bakery, Le Hayat, Falafil Dubai)
  are NOT seeded — add them only after an on-foot price check.
- No juice-corner entry: no standalone juice shop with a public menu
  was found near campus.

# open: meal -> [open minute of day, close minute of day]. A missing meal
# means the shop does not serve it. speed: fast | medium | slow.
# A dish: veg, fried, heavy, protein are coarse observable tags only.
# Never invent nutrition scores.
"""

# ---------------------------------------------------------------- catalog
EATERIES = [
    {
        # CUSAT Restaurant — campus canteen, University Road, inside campus.
        # Hours 7:00 AM-9:30 PM (Skip Menu / Google listing). Prices ESTIMATE:
        # old reviews quote meals Rs.25 / dosa Rs.20 (stale); listing range
        # Rs.1-200/person. VERIFY ON FOOT before quoting these as fact.
        "id": "cusat_restaurant", "name": "CUSAT Restaurant",
        "area": "University Road, inside campus", "walk_mins": 3, "auto_mins": 3, "auto_cost": 0,
        "speed": "fast", "prep_mins": 6,
        "open": {"breakfast": [420, 630], "lunch": [660, 930], "dinner": [1050, 1290]},
        "menu": {
            "breakfast": [
                {"dish_id": "cus_idli", "name": "Idli + Sambar", "price": 30, "veg": True, "fried": False, "heavy": False, "protein": False},
                {"dish_id": "cus_masala_dosa", "name": "Masala Dosa", "price": 40, "veg": True, "fried": False, "heavy": False, "protein": False},
            ],
            "lunch": [
                {"dish_id": "cus_veg_meals", "name": "Veg Meals", "price": 80, "veg": True, "fried": False, "heavy": False, "protein": False},
                {"dish_id": "cus_egg_parotta", "name": "Egg Curry + Parotta", "price": 70, "veg": False, "fried": False, "heavy": False, "protein": True},
                {"dish_id": "cus_chicken_rice", "name": "Chicken Curry + Rice", "price": 110, "veg": False, "fried": False, "heavy": False, "protein": True},
            ],
            "dinner": [
                {"dish_id": "cus_chapati_dal", "name": "Chapati + Dal Curry", "price": 50, "veg": True, "fried": False, "heavy": False, "protein": False},
                {"dish_id": "cus_egg_parotta_d", "name": "Egg Curry + Parotta", "price": 70, "veg": False, "fried": False, "heavy": False, "protein": True},
            ],
        },
    },
    {
        # Al Taza — shawarma, South Kalamassery. Prices VERIFIED from the
        # official menu, al-taza.com/menu, read 11 Dec 2026. Open till 12 AM.
        "id": "al_taza", "name": "Al Taza",
        "area": "South Kalamassery", "walk_mins": 20, "auto_mins": 5, "auto_cost": 25,
        "speed": "medium", "prep_mins": 10,
        "open": {"lunch": [690, 960], "dinner": [1050, 1320]},
        "menu": {
            "lunch": [
                {"dish_id": "taza_normal_shawarma", "name": "Normal Chicken Shawarma", "price": 155, "veg": False, "fried": False, "heavy": False, "protein": True},
                {"dish_id": "taza_veg_roll", "name": "Veg Roll", "price": 110, "veg": True, "fried": False, "heavy": False, "protein": False},
                {"dish_id": "taza_paneer_roll", "name": "Paneer Roll", "price": 200, "veg": True, "fried": False, "heavy": False, "protein": True},
            ],
            "dinner": [
                {"dish_id": "taza_normal_shawarma_d", "name": "Normal Chicken Shawarma", "price": 155, "veg": False, "fried": False, "heavy": False, "protein": True},
                {"dish_id": "taza_full_meat", "name": "Full Meat Shawarma", "price": 200, "veg": False, "fried": False, "heavy": False, "protein": True},
                {"dish_id": "taza_special", "name": "Al Taza Special Shawarma", "price": 230, "veg": False, "fried": False, "heavy": False, "protein": True},
                {"dish_id": "taza_plate", "name": "Plate Shawarma", "price": 275, "veg": False, "fried": False, "heavy": True, "protein": True},
            ],
        },
    },
    {
        # Kismath Restaurant — University Road. Prices VERIFIED from Justdial
        # menu pages, read 11 Dec 2026 (same figures across many pages).
        # Hours 11:00 AM-10:30 PM.
        "id": "kismath", "name": "Kismath Restaurant",
        "area": "University Road", "walk_mins": 15, "auto_mins": 4, "auto_cost": 20,
        "speed": "medium", "prep_mins": 10,
        "open": {"lunch": [660, 960], "dinner": [1050, 1350]},
        "menu": {
            "lunch": [
                {"dish_id": "kis_butter_chicken", "name": "Butter Chicken", "price": 130, "veg": False, "fried": False, "heavy": True, "protein": True},
                {"dish_id": "kis_egg_fried_rice", "name": "Egg Fried Rice", "price": 160, "veg": False, "fried": True, "heavy": False, "protein": True},
                {"dish_id": "kis_chicken_noodles", "name": "Chicken Noodles", "price": 170, "veg": False, "fried": False, "heavy": False, "protein": True},
            ],
            "dinner": [
                {"dish_id": "kis_butter_chicken_d", "name": "Butter Chicken", "price": 130, "veg": False, "fried": False, "heavy": True, "protein": True},
                {"dish_id": "kis_garlic_chicken", "name": "Garlic Chicken", "price": 160, "veg": False, "fried": False, "heavy": False, "protein": True},
                {"dish_id": "kis_schezwan_rice", "name": "Chicken Schezwan Fried Rice", "price": 190, "veg": False, "fried": True, "heavy": False, "protein": True},
            ],
        },
    },
    {
        # Hotel Sree Aryaas — pure veg, NH-47 Kalamassery. Prices VERIFIED
        # from Magicpin menu, read 11 Dec 2026. Hours unverified (typical
        # South Indian hours used, marked here as estimated).
        "id": "sree_aryaas", "name": "Hotel Sree Aryaas (Pure Veg)",
        "area": "NH-47, Kalamassery", "walk_mins": 22, "auto_mins": 5, "auto_cost": 25,
        "speed": "medium", "prep_mins": 8,
        "open": {"breakfast": [390, 630], "lunch": [660, 930], "dinner": [1050, 1290]},
        "menu": {
            "breakfast": [
                {"dish_id": "aryaas_masala_dosa", "name": "Masala Dosa", "price": 100, "veg": True, "fried": False, "heavy": False, "protein": False},
                {"dish_id": "aryaas_plain_roast", "name": "Plain Roast", "price": 70, "veg": True, "fried": False, "heavy": False, "protein": False},
                {"dish_id": "aryaas_vada", "name": "Uzhunnu Vada", "price": 20, "veg": True, "fried": True, "heavy": False, "protein": False},
            ],
            "lunch": [
                {"dish_id": "aryaas_veg_biriyani", "name": "Veg Biryani", "price": 90, "veg": True, "fried": False, "heavy": True, "protein": False},
                {"dish_id": "aryaas_masala_dosa_l", "name": "Masala Dosa", "price": 100, "veg": True, "fried": False, "heavy": False, "protein": False},
                {"dish_id": "aryaas_chapati", "name": "1 Chapati", "price": 17, "veg": True, "fried": False, "heavy": False, "protein": False},
            ],
            "dinner": [
                {"dish_id": "aryaas_ghee_roast", "name": "Ghee Roast Dosa", "price": 90, "veg": True, "fried": True, "heavy": False, "protein": False},
                {"dish_id": "aryaas_chapati_d", "name": "1 Chapati", "price": 17, "veg": True, "fried": False, "heavy": False, "protein": False},
                {"dish_id": "aryaas_paneer_butter", "name": "Paneer Butter Masala", "price": 140, "veg": True, "fried": False, "heavy": True, "protein": True},
            ],
        },
    },
    {
        # Biriyani Souq — Malabar biriyani, right by campus (PMH, opposite
        # Dream Valley Housings, CUSAT). Chicken Biriyani ~Rs.100 is
        # APPROX: review-reported on Skip Menu, read 11 Dec 2026, not a
        # printed menu price. Lunch only (dinner unverified).
        "id": "biriyani_souq", "name": "Biriyani Souq",
        "area": "CUSAT, near campus", "walk_mins": 6, "auto_mins": 4, "auto_cost": 0,
        "speed": "fast", "prep_mins": 12,
        "open": {"lunch": [690, 930]},
        "menu": {
            "lunch": [
                {"dish_id": "souq_chicken_biriyani", "name": "Chicken Biriyani", "price": 100, "veg": False, "fried": False, "heavy": True, "protein": True},
            ],
        },
    },
    {
        # Pallath Restaurant — HMT Road. Prices VERIFIED from Justdial menu,
        # read 11 Dec 2026. Open until 1:30 AM.
        "id": "pallath", "name": "Pallath Restaurant",
        "area": "HMT Road, Kalamassery", "walk_mins": 30, "auto_mins": 7, "auto_cost": 30,
        "speed": "medium", "prep_mins": 12,
        "open": {"lunch": [690, 960], "dinner": [1050, 1410]},
        "menu": {
            "lunch": [
                {"dish_id": "pal_egg_biriyani", "name": "Egg Biryani", "price": 160, "veg": False, "fried": False, "heavy": True, "protein": True},
                {"dish_id": "pal_beef_biriyani", "name": "Beef Biryani", "price": 200, "veg": False, "fried": False, "heavy": True, "protein": True},
            ],
            "dinner": [
                {"dish_id": "pal_beef_biriyani_d", "name": "Beef Biryani", "price": 200, "veg": False, "fried": False, "heavy": True, "protein": True},
                {"dish_id": "pal_mutton_biriyani", "name": "Mutton Biryani", "price": 340, "veg": False, "fried": False, "heavy": True, "protein": True},
                {"dish_id": "pal_egg_biriyani_d", "name": "Egg Biryani", "price": 160, "veg": False, "fried": False, "heavy": True, "protein": True},
            ],
        },
    },
    {
        # Thaal Kitchen — Kerala + Arabian, Kalamassery. Prices APPROX:
        # chain menu from Zomato (MG Road outlet), read 11 Dec 2026; the
        # Kalamassery outlet's own prices are unverified and other sources
        # list lower figures, so treat these as the high end.
        "id": "thaal", "name": "Thaal Kitchen",
        "area": "Kalamassery", "walk_mins": 18, "auto_mins": 5, "auto_cost": 25,
        "speed": "medium", "prep_mins": 12,
        "open": {"breakfast": [480, 630], "lunch": [660, 960], "dinner": [1050, 1320]},
        "menu": {
            "breakfast": [
                {"dish_id": "thaal_thattu_dosa", "name": "Thattu Dosa", "price": 10, "veg": True, "fried": False, "heavy": False, "protein": False},
            ],
            "lunch": [
                {"dish_id": "thaal_chicken_biriyani", "name": "Chicken Biriyani", "price": 280, "veg": False, "fried": False, "heavy": True, "protein": True},
                {"dish_id": "thaal_veg_biriyani", "name": "Veg Biriyani", "price": 200, "veg": True, "fried": False, "heavy": True, "protein": False},
                {"dish_id": "thaal_chicken_shawarma", "name": "Chicken Shawarma", "price": 220, "veg": False, "fried": False, "heavy": False, "protein": True},
            ],
            "dinner": [
                {"dish_id": "thaal_alfaham", "name": "Alfaham Chicken (Normal)", "price": 250, "veg": False, "fried": False, "heavy": True, "protein": True},
                {"dish_id": "thaal_chicken_biriyani_d", "name": "Chicken Biriyani", "price": 280, "veg": False, "fried": False, "heavy": True, "protein": True},
                {"dish_id": "thaal_ghee_rice", "name": "Ghee Rice", "price": 140, "veg": True, "fried": False, "heavy": False, "protein": False},
            ],
        },
    },
    {
        # Dindigul Thalappakatti — Kalamassery. Prices APPROX: chain-standard
        # from Zomato (other outlets), read 11 Dec 2026; this outlet's own
        # prices are unverified.
        "id": "thalappakatti", "name": "Dindigul Thalappakatti",
        "area": "Kalamassery", "walk_mins": 17, "auto_mins": 5, "auto_cost": 25,
        "speed": "medium", "prep_mins": 12,
        "open": {"lunch": [660, 960], "dinner": [1050, 1320]},
        "menu": {
            "lunch": [
                {"dish_id": "tpk_chicken_biriyani", "name": "Thalappakatti Chicken Biryani", "price": 320, "veg": False, "fried": False, "heavy": True, "protein": True},
                {"dish_id": "tpk_veg_biriyani", "name": "Veg Biryani", "price": 275, "veg": True, "fried": False, "heavy": True, "protein": False},
                {"dish_id": "tpk_egg_biriyani", "name": "Egg Biryani", "price": 275, "veg": False, "fried": False, "heavy": True, "protein": True},
            ],
            "dinner": [
                {"dish_id": "tpk_chicken_biriyani_d", "name": "Thalappakatti Chicken Biryani", "price": 320, "veg": False, "fried": False, "heavy": True, "protein": True},
                {"dish_id": "tpk_mutton_kola", "name": "Mutton Kola Biryani", "price": 350, "veg": False, "fried": False, "heavy": True, "protein": True},
                {"dish_id": "tpk_veg_meals", "name": "Veg Meals", "price": 199, "veg": True, "fried": False, "heavy": False, "protein": False},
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
# Which meals are usually eaten OUT, and the typical spend — now priced
# from the real catalog: Monday/Thursday dinner-out is usually the ~Rs.100
# Biriyani Souq biriyani; Friday/Saturday dinner-out is usually Al Taza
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
# Wednesday rush cap Rs.84, class at 2, Aryaas chapati tight by auto.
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
        "pending_commits": [{"shop_id": "sree_aryaas", "dish_id": "aryaas_masala_dosa", "amount": 100}],
        "history": [
            {"date": "2026-12-15", "meal": "lunch", "heavy": True, "cost": 200, "shop_id": "pallath"},
            {"date": "2026-12-16", "meal": "dinner", "heavy": True, "cost": 280, "shop_id": "thaal"},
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
            {"date": "2026-12-15", "meal": "lunch", "heavy": True, "cost": 200, "shop_id": "pallath"},
        ],
        "next_class_at": "2026-12-16T14:00:00",
        "squad": [
            {"name": "Rahul", "cap": 120, "source": "live", "set_days_ago": 0, "veg": False, "no_deep_fried": False},
            {"name": "Arjun", "cap": 80, "source": "dated", "set_days_ago": 4, "veg": True, "no_deep_fried": False},
        ],
        "pings": {},
    },
}

# No DEFAULT_SQUAD: real users start with an empty squad and add
# friends by registered username. Scenario squads above are demo states.
