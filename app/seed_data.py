"""MessMind seed data — eateries, mess timetable, weekday habits, demo scenarios.

All shop names, prices and menus here are SEEDED DEMO PLACEHOLDERS around
CUSAT areas, not verified real data. They exist so the engine, simulator
and benchmark run end to end. Real names/prices swap in by editing this
file only — no code changes.
"""

# ---------------------------------------------------------------- catalog
# open: meal -> [open minute of day, close minute of day]
# speed: fast | medium | slow ; prep_mins is the typical serving wait.
# A dish: veg, fried, heavy, protein are coarse observable tags only.
# Never invent nutrition scores.

EATERIES = [
    {
        "id": "annapoorna", "name": "Annapoorna Tiffin Centre",
        "area": "University Road", "walk_mins": 8, "auto_mins": 5, "auto_cost": 20,
        "speed": "fast", "prep_mins": 8,
        "open": {"breakfast": [390, 600], "lunch": [690, 930], "dinner": [1110, 1290]},
        "menu": {
            "breakfast": [
                {"dish_id": "anna_idli", "name": "Idli + Sambar (2 pc)", "price": 35, "veg": True, "fried": False, "heavy": False, "protein": False},
                {"dish_id": "anna_dosa", "name": "Masala Dosa", "price": 50, "veg": True, "fried": False, "heavy": False, "protein": False},
            ],
            "lunch": [
                {"dish_id": "anna_chapati", "name": "3 Chapati + Veg Kurma", "price": 55, "veg": True, "fried": False, "heavy": False, "protein": False},
                {"dish_id": "anna_meals", "name": "Veg Meals", "price": 70, "veg": True, "fried": False, "heavy": False, "protein": False},
                {"dish_id": "anna_friedrice", "name": "Veg Fried Rice", "price": 80, "veg": True, "fried": True, "heavy": False, "protein": False},
            ],
            "dinner": [
                {"dish_id": "anna_chapati_d", "name": "Chapati + Veg Kurma", "price": 55, "veg": True, "fried": False, "heavy": False, "protein": False},
                {"dish_id": "anna_friedrice_d", "name": "Veg Fried Rice", "price": 80, "veg": True, "fried": True, "heavy": False, "protein": False},
            ],
        },
    },
    {
        "id": "hmt_biriyani", "name": "HMT Junction Biriyani House",
        "area": "HMT Junction", "walk_mins": 14, "auto_mins": 6, "auto_cost": 20,
        "speed": "medium", "prep_mins": 12,
        "open": {"breakfast": [420, 600], "lunch": [690, 960], "dinner": [1110, 1320]},
        "menu": {
            "breakfast": [
                {"dish_id": "hmt_appam", "name": "Appam + Veg Stew", "price": 55, "veg": True, "fried": False, "heavy": False, "protein": False},
            ],
            "lunch": [
                {"dish_id": "hmt_chicken_biriyani", "name": "Chicken Dum Biriyani", "price": 120, "veg": False, "fried": False, "heavy": True, "protein": True},
                {"dish_id": "hmt_veg_biriyani", "name": "Veg Biriyani", "price": 100, "veg": True, "fried": False, "heavy": True, "protein": False},
            ],
            "dinner": [
                {"dish_id": "hmt_chicken_biriyani_d", "name": "Chicken Dum Biriyani", "price": 120, "veg": False, "fried": False, "heavy": True, "protein": True},
                {"dish_id": "hmt_parotta", "name": "Parotta + Chicken Curry", "price": 95, "veg": False, "fried": False, "heavy": True, "protein": True},
            ],
        },
    },
    {
        "id": "pipeline_shawarma", "name": "Pipeline Shawarma Hub",
        "area": "Pipeline Road", "walk_mins": 10, "auto_mins": 5, "auto_cost": 20,
        "speed": "medium", "prep_mins": 10,
        "open": {"breakfast": [420, 600], "lunch": [690, 960], "dinner": [1110, 1320]},
        "menu": {
            "breakfast": [
                {"dish_id": "pipe_omelette", "name": "Bread Omelette", "price": 45, "veg": False, "fried": True, "heavy": False, "protein": True},
            ],
            "lunch": [
                {"dish_id": "pipe_shawarma_roll", "name": "Whole Meat Roll", "price": 90, "veg": False, "fried": False, "heavy": False, "protein": True},
                {"dish_id": "pipe_plate", "name": "Shawarma Plate + Rice", "price": 110, "veg": False, "fried": False, "heavy": True, "protein": True},
            ],
            "dinner": [
                {"dish_id": "pipe_shawarma_roll_d", "name": "Whole Meat Roll", "price": 90, "veg": False, "fried": False, "heavy": False, "protein": True},
            ],
        },
    },
    {
        "id": "campus_canteen", "name": "Campus Canteen",
        "area": "SOE Campus", "walk_mins": 5, "auto_mins": 3, "auto_cost": 0,
        "speed": "fast", "prep_mins": 6,
        "open": {"breakfast": [390, 600], "lunch": [690, 930], "dinner": [1110, 1260]},
        "menu": {
            "breakfast": [
                {"dish_id": "cant_puttu", "name": "Puttu + Kadala Curry", "price": 40, "veg": True, "fried": False, "heavy": False, "protein": True},
                {"dish_id": "cant_idli", "name": "Idli + Sambar", "price": 30, "veg": True, "fried": False, "heavy": False, "protein": False},
            ],
            "lunch": [
                {"dish_id": "cant_veg_meals", "name": "Veg Meals", "price": 60, "veg": True, "fried": False, "heavy": False, "protein": False},
                {"dish_id": "cant_egg", "name": "Egg Curry + Parotta", "price": 65, "veg": False, "fried": False, "heavy": False, "protein": True},
                {"dish_id": "cant_chicken", "name": "Chicken Curry + Rice", "price": 95, "veg": False, "fried": False, "heavy": False, "protein": True},
            ],
            "dinner": [
                {"dish_id": "cant_chapati", "name": "Chapati + Dal Curry", "price": 50, "veg": True, "fried": False, "heavy": False, "protein": False},
                {"dish_id": "cant_egg_d", "name": "Egg Curry + Parotta", "price": 65, "veg": False, "fried": False, "heavy": False, "protein": True},
            ],
        },
    },
    {
        "id": "gate_bakery", "name": "Gate Bakery & Snacks",
        "area": "Main Gate", "walk_mins": 3, "auto_mins": 2, "auto_cost": 0,
        "speed": "fast", "prep_mins": 3,
        "open": {"breakfast": [390, 660], "lunch": [690, 960], "dinner": [1110, 1260]},
        "menu": {
            "breakfast": [
                {"dish_id": "gate_bun", "name": "Bun + Jam + Tea", "price": 30, "veg": True, "fried": False, "heavy": False, "protein": False},
                {"dish_id": "gate_puffs", "name": "Veg Puffs (2 pc)", "price": 35, "veg": True, "fried": True, "heavy": False, "protein": False},
            ],
            "lunch": [
                {"dish_id": "gate_puffs_l", "name": "Veg Puffs (2 pc)", "price": 35, "veg": True, "fried": True, "heavy": False, "protein": False},
                {"dish_id": "gate_sandwich", "name": "Veg Sandwich", "price": 45, "veg": True, "fried": False, "heavy": False, "protein": False},
            ],
            "dinner": [
                {"dish_id": "gate_sandwich_d", "name": "Veg Sandwich", "price": 45, "veg": True, "fried": False, "heavy": False, "protein": False},
            ],
        },
    },
    {
        "id": "south_meals", "name": "South Kalamassery Meals",
        "area": "South Kalamassery", "walk_mins": 12, "auto_mins": 5, "auto_cost": 20,
        "speed": "medium", "prep_mins": 10,
        "open": {"breakfast": [420, 600], "lunch": [690, 930], "dinner": [1110, 1290]},
        "menu": {
            "breakfast": [
                {"dish_id": "south_dosa", "name": "Plain Dosa + Chutney", "price": 40, "veg": True, "fried": False, "heavy": False, "protein": False},
            ],
            "lunch": [
                {"dish_id": "south_fish", "name": "Fish Meals", "price": 85, "veg": False, "fried": False, "heavy": False, "protein": True},
                {"dish_id": "south_veg", "name": "Veg Meals", "price": 65, "veg": True, "fried": False, "heavy": False, "protein": False},
            ],
            "dinner": [
                {"dish_id": "south_fish_d", "name": "Fish Curry + Rice", "price": 85, "veg": False, "fried": False, "heavy": False, "protein": True},
                {"dish_id": "south_chapati", "name": "Chapati + Veg Curry", "price": 55, "veg": True, "fried": False, "heavy": False, "protein": False},
            ],
        },
    },
    {
        "id": "juice_corner", "name": "Juice & Fruit Corner",
        "area": "University Road", "walk_mins": 6, "auto_mins": 4, "auto_cost": 0,
        "speed": "fast", "prep_mins": 4,
        "open": {"breakfast": [390, 660], "lunch": [690, 960], "dinner": [1110, 1260]},
        "menu": {
            "breakfast": [
                {"dish_id": "juice_fruits", "name": "Fruit Salad Bowl", "price": 50, "veg": True, "fried": False, "heavy": False, "protein": False},
                {"dish_id": "juice_mango", "name": "Mango Juice", "price": 40, "veg": True, "fried": False, "heavy": False, "protein": False},
            ],
            "lunch": [
                {"dish_id": "juice_fruits_l", "name": "Fruit Salad Bowl", "price": 50, "veg": True, "fried": False, "heavy": False, "protein": False},
            ],
            "dinner": [
                {"dish_id": "juice_mango_d", "name": "Mango Juice", "price": 40, "veg": True, "fried": False, "heavy": False, "protein": False},
            ],
        },
    },
    {
        "id": "dosa_point", "name": "Dosa Point",
        "area": "Pipeline Road", "walk_mins": 9, "auto_mins": 5, "auto_cost": 20,
        "speed": "fast", "prep_mins": 9,
        "open": {"breakfast": [390, 600], "lunch": [690, 930], "dinner": [1110, 1290]},
        "menu": {
            "breakfast": [
                {"dish_id": "dosa_masala", "name": "Masala Dosa", "price": 50, "veg": True, "fried": False, "heavy": False, "protein": False},
                {"dish_id": "dosa_ghee", "name": "Ghee Roast Dosa", "price": 60, "veg": True, "fried": True, "heavy": False, "protein": False},
            ],
            "lunch": [
                {"dish_id": "dosa_masala_l", "name": "Masala Dosa", "price": 50, "veg": True, "fried": False, "heavy": False, "protein": False},
                {"dish_id": "dosa_meals", "name": "Dosa + Veg Kurma", "price": 55, "veg": True, "fried": False, "heavy": False, "protein": False},
            ],
            "dinner": [
                {"dish_id": "dosa_masala_d", "name": "Masala Dosa", "price": 50, "veg": True, "fried": False, "heavy": False, "protein": False},
            ],
        },
    },
]

# ---------------------------------------------------------------- mess timetable
# weekday (0=Mon) -> meal -> dishes. available=False means mess is closed
# for that meal (e.g. Sunday dinner). Mess is a Rs.0 eatery, 2 min walk.
MESS_TIMETABLE = {
    0: {  # Monday
        "breakfast": [{"name": "Idli + Sambar", "veg": True, "fried": False, "heavy": False}],
        "lunch": [{"name": "Brown Rice, Sambar, Cabbage Thoran & Curd", "veg": True, "fried": False, "heavy": False}],
        "dinner": [{"name": "Chapati + Veg Kurma", "veg": True, "fried": False, "heavy": False}],
    },
    1: {  # Tuesday
        "breakfast": [{"name": "Puttu + Kadala Curry", "veg": True, "fried": False, "heavy": False}],
        "lunch": [{"name": "Rice, Dal, Beetroot Thoran & Papad", "veg": True, "fried": False, "heavy": False}],
        "dinner": [{"name": "Dosa + Sambar", "veg": True, "fried": False, "heavy": False}],
    },
    2: {  # Wednesday
        "breakfast": [{"name": "Appam + Veg Stew", "veg": True, "fried": False, "heavy": False}],
        "lunch": [{"name": "Rice, Sambar, Beans Thoran & Curd", "veg": True, "fried": False, "heavy": False}],
        "dinner": [{"name": "Chapati + Dal Curry", "veg": True, "fried": False, "heavy": False}],
    },
    3: {  # Thursday
        "breakfast": [{"name": "Idli + Sambar", "veg": True, "fried": False, "heavy": False}],
        "lunch": [{"name": "Rice, Rasam, Potato Thoran & Curd", "veg": True, "fried": False, "heavy": False}],
        "dinner": [{"name": "Rice + Veg Kurma", "veg": True, "fried": False, "heavy": False}],
    },
    4: {  # Friday
        "breakfast": [{"name": "Dosa + Chutney", "veg": True, "fried": False, "heavy": False}],
        "lunch": [{"name": "Rice, Sambar, Cabbage Thoran & Egg Curry", "veg": False, "fried": False, "heavy": False}],
        "dinner": [{"name": "Chapati + Chicken Curry", "veg": False, "fried": False, "heavy": False}],
    },
    5: {  # Saturday
        "breakfast": [{"name": "Puttu + Banana", "veg": True, "fried": False, "heavy": False}],
        "lunch": [{"name": "Rice, Dal, Carrot Thoran & Curd", "veg": True, "fried": False, "heavy": False}],
        "dinner": [{"name": "Dosa + Veg Kurma", "veg": True, "fried": False, "heavy": False}],
    },
    6: {  # Sunday
        "breakfast": [{"name": "Idli + Sambar", "veg": True, "fried": False, "heavy": False}],
        "lunch": [{"name": "Rice, Sambar, Thoran & Payasam", "veg": True, "fried": False, "heavy": False}],
        "dinner": [],  # mess closed Sunday dinner
    },
}

# ---------------------------------------------------------------- weekday habits (seeded)
# Which meals are usually eaten OUT, and the typical spend. The LLM layer
# is meant to learn these from real meal history; seeds are the starting
# point and are shown as such.
WEEKDAY_HABITS = {
    "monday": {"dinner_out": True, "dinner_typical": 80, "lunch_out": False, "lunch_typical": 0},
    "tuesday": {"dinner_out": False, "dinner_typical": 0, "lunch_out": False, "lunch_typical": 0},
    "wednesday": {"dinner_out": False, "dinner_typical": 0, "lunch_out": False, "lunch_typical": 0},
    "thursday": {"dinner_out": True, "dinner_typical": 70, "lunch_out": False, "lunch_typical": 0},
    "friday": {"dinner_out": True, "dinner_typical": 80, "lunch_out": False, "lunch_typical": 0},
    "saturday": {"dinner_out": True, "dinner_typical": 90, "lunch_out": True, "lunch_typical": 70},
    "sunday": {"dinner_out": False, "dinner_typical": 0, "lunch_out": False, "lunch_typical": 0},
}

# ---------------------------------------------------------------- demo scenarios (context-shift simulator)
# now: simulated clock. week_start: Monday of that week. confirmed /
# unconfirmed are rupees spent this week. history: recent meals.
# Numbers are chosen so the demo states match the verified prototype
# maths: Monday safe burn ~Rs.107, Thursday envelope Rs.47 with a
# Rs.70 dinner habit that no longer fits, Wednesday rush cap Rs.84.
SCENARIOS = {
    "monday": {
        "label": "Monday Fresh",
        "now": "2026-12-14T12:40:00",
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
        "pings": {"annapoorna": {"status": "open", "mins_ago": 64}},
    },
    "thursday": {
        "label": "Thursday Tight + Cooldown",
        "now": "2026-12-17T12:40:00",
        "week_start": "2026-12-14",
        "weekly_allowance": 750,
        "confirmed_spent": 505,
        "pending_commits": [{"shop_id": "annapoorna", "dish_id": "anna_chapati", "amount": 55}],
        "history": [
            {"date": "2026-12-15", "meal": "lunch", "heavy": True, "cost": 120, "shop_id": "hmt_biriyani"},
            {"date": "2026-12-16", "meal": "dinner", "heavy": True, "cost": 120, "shop_id": "hmt_biriyani"},
        ],
        "next_class_at": "2026-12-17T14:00:00",
        "squad": [
            {"name": "Rahul", "cap": 120, "source": "live", "set_days_ago": 0, "veg": False, "no_deep_fried": False},
            {"name": "Arjun", "cap": 80, "source": "dated", "set_days_ago": 4, "veg": True, "no_deep_fried": False},
        ],
        "pings": {"annapoorna": {"status": "open", "mins_ago": 64}},
    },
    "rush": {
        "label": "1:18 PM Rush",
        "now": "2026-12-16T13:18:00",
        "week_start": "2026-12-14",
        "weekly_allowance": 750,
        "confirmed_spent": 330,
        "pending_commits": [],
        "history": [
            {"date": "2026-12-15", "meal": "lunch", "heavy": True, "cost": 120, "shop_id": "hmt_biriyani"},
        ],
        "next_class_at": "2026-12-16T14:00:00",
        "squad": [
            {"name": "Rahul", "cap": 120, "source": "live", "set_days_ago": 0, "veg": False, "no_deep_fried": False},
            {"name": "Arjun", "cap": 80, "source": "dated", "set_days_ago": 4, "veg": True, "no_deep_fried": False},
        ],
        "pings": {},
    },
}

DEFAULT_SQUAD = SCENARIOS["monday"]["squad"]
