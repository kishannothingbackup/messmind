"""MessMind guardrail engine — pure, deterministic, no I/O.

Architecture (12 Dec 2026): deterministic guardrails around an LLM
ranker. This module owns everything that must never be wrong — money
maths, vetoes, cooldown, group cap, opening hours, class feasibility
and skip mutes — and emits the candidate set of dishes allowed right
now, plus a deterministic fallback ranking of that set. The API layer
may then ask the LLM to rank *only those candidates* for taste,
variety and mood, validating every returned dish_id against the set;
if the model is down or invents an id, this fallback ranking stands
and is labelled as such. Same snapshot in, same guardrails and same
fallback out. The benchmark, simulator and unit tests drive this core
directly, without HTTP, database or LLM.

The 11 guardrail rules (see the architecture doc):
 1 Meal routing by clock            7 Class-break cutoff (soft)
 2 Mess parity at Rs.0              8 Group intersection
 3 Weekly burn (safe daily burn)    9 Skip learning
 4 Later-meal reserve              10 Queue staleness (45 min)
 5 Rest-of-week check              11 Budget confidence
 6 Heavy-meal cooldown

Money maths, the part that must never be wrong:
  money_left  = allowance - confirmed_spent - unconfirmed
  safe_today  = money_left // days_left          (floor, min 0)
  meal_cap    = max(0, safe_today - later_meal_reserve)
  landed_cost = dish price + auto fare (only when walking takes >12 min)

Weekly pool (live snapshots only, snapshot["weekly_pool"]; scenario and
benchmark snapshots omit it and keep the legacy maths above exactly, so
their published numbers never move): the allowance is one pool for the
week, not seven rigid daily caps. Unspent money already rolls forward
through money_left // days_left; pool mode additionally (a) scales the
later-meal reserve to at most 60% of safe_today so a big dinner habit
can never zero today's lunch cap while money remains, and (b) lets the
meal cap borrow headroom from the pool when the rest of the week's
planned outs are already covered (see meal_cap_numbers). Rollover is
reported in budget.rollover_saved so saving early in the week is
visible later in the week.

Learn & Adapt (snapshot["learned"], mined in app/learning.py) adjusts
scores only, after every hard rule has already filtered the options:
budget cap, cooldown block, veg/no-fried vetoes and group cap are
never overridden. Total learned adjustment per option is capped at
+/-15 points.

Fallback scoring (used when the LLM ranker is unavailable, and to
prefilter its candidate list): mess scores MESS_BASE_SCORE (65) +
special-dish bonus + ate-out-last-meal bonus + learned adjustment.
Outside dishes score on a comparable 0-100 scale from price-vs-cap,
walk time, light/protein, tight/unverified penalties, a variety
bonus when mess has repeated, and the learned adjustment (see
_outside_score). Price points saturate once a dish costs at most
half the cap: below that, being Rs.10 cheaper earns nothing, so the
fallback stops crowning the cheapest canteen combo every day and
walk/flags/learned signals decide among comfortably-affordable
dishes. Mess still wins when money is tight (price-vs-cap collapses
the outside score), when hard rules block the outside options, and
on genuinely good mess days. Ties go to mess. Alternatives are
diversified (max 2 per shop, mess always present when it is not the
hero) — a presentation guarantee applied to both rankings.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from .ranking import (clean_reasons, diversify_alternatives,
                      hero_learned_notes)

# Meal windows as (open minute, close minute). Outside these, the engine
# decides for the next upcoming meal and says so.
MEAL_WINDOWS = {
    "breakfast": (360, 630),    # 06:00 - 10:30
    "lunch": (660, 930),        # 11:00 - 15:30
    "dinner": (1050, 1320),     # 17:30 - 22:00
}
MEAL_ORDER = ["breakfast", "lunch", "dinner"]

PING_FRESH_MINS = 45        # rule 10: older than this -> unverified
COOLDOWN_HEAVY_IN_DAYS = 2  # rule 6: this many heavy meals in 4 days blocks heavy
COOLDOWN_WINDOW_DAYS = 4
TIGHT_MARGIN_MINS = 7       # rule 7: this much slack or less -> "Tight"
WALK_AUTO_THRESHOLD = 12    # walk longer than this -> auto, fare added
SKIP_MUTE_DAYS = 7          # rule 9: 2 skips -> mute this long
DEFAULT_EATING_MINS = 15


def _parse_dt(value):
    if value is None:
        return None
    dt = value if isinstance(value, datetime) else datetime.fromisoformat(value)
    if dt.tzinfo is not None:
        # Defence in depth: snapshot clocks are naive IST, but if a
        # tz-aware value ever slips through, convert rather than
        # reading its wall time as IST (2:50 pm IST sent as UTC
        # 09:20Z once resolved to breakfast).
        from zoneinfo import ZoneInfo
        dt = dt.astimezone(ZoneInfo("Asia/Kolkata")).replace(tzinfo=None)
    return dt


def _mins_of_day(now: datetime) -> int:
    return now.hour * 60 + now.minute


# Representative clock time for a next-meal decision: the moment the
# meal is actually eaten, so shop hours / weekday scope are judged
# then, not at the (possibly previous-evening) request time. Matches
# the frontend day/meal picker's representative times.
MEAL_REPRESENTATIVE_MINS = {
    "breakfast": 8 * 60 + 15,   # 08:15
    "lunch": 13 * 60,           # 13:00
    "dinner": 20 * 60,          # 20:00
}

WEEKDAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday",
                 "Friday", "Saturday", "Sunday"]


def resolve_meal_slot(now: datetime):
    """Rule 1. Returns (meal, is_next_meal, meal_dt).

    meal_dt is when the decided meal happens: `now` inside a window;
    the representative time later today in a gap (10:45 -> today's
    lunch, 16:00 -> today's dinner, 00:30 -> today's breakfast);
    and TOMORROW's representative breakfast time after the dinner
    window closes (22:00-23:59 -> next day's breakfast, date and
    weekday rolled forward — Saturday 22:51 decides Sunday
    breakfast, never Saturday's). Everything weekday-scoped (mess
    menu, learned patterns, habits, shop hours, week maths) must
    key off meal_dt, not the request clock."""
    m = _mins_of_day(now)
    for meal in MEAL_ORDER:
        start, end = MEAL_WINDOWS[meal]
        if start <= m < end:
            return meal, False, now
    for meal in MEAL_ORDER:
        if m < MEAL_WINDOWS[meal][0]:
            rep = MEAL_REPRESENTATIVE_MINS[meal]
            return meal, True, now.replace(hour=rep // 60,
                                           minute=rep % 60,
                                           second=0, microsecond=0)
    rep = MEAL_REPRESENTATIVE_MINS["breakfast"]
    tomorrow = now + timedelta(days=1)
    return "breakfast", True, tomorrow.replace(hour=rep // 60,
                                               minute=rep % 60,
                                               second=0, microsecond=0)


def resolve_meal(now: datetime):
    """Rule 1. Returns (meal, is_next_meal). Prefer
    resolve_meal_slot wherever the meal's date matters."""
    meal, is_next, _ = resolve_meal_slot(now)
    return meal, is_next


def _meals_left_today(now: datetime, meal: str):
    """Meals from `meal` onwards today, e.g. lunch -> [lunch, dinner]."""
    idx = MEAL_ORDER.index(meal)
    return MEAL_ORDER[idx:]


def _weekday_name(now: datetime) -> str:
    return ["monday", "tuesday", "wednesday", "thursday",
            "friday", "saturday", "sunday"][now.weekday()]


def _travel_options(shop: dict):
    """Walk first; auto only if it is quicker. Returns [(mode, mins, fare)]."""
    opts = [("walk", shop["walk_mins"], 0)]
    auto_mins = shop.get("auto_mins")
    if auto_mins is not None and auto_mins < shop["walk_mins"]:
        opts.append(("auto", auto_mins, shop.get("auto_cost", 0)))
    return opts


def _shop_open(shop: dict, meal: str, now: datetime) -> bool:
    window = shop.get("open", {}).get(meal)
    if not window:
        return False
    return window[0] <= _mins_of_day(now) < window[1]


def _ping_state(pings: dict, shop_id: str):
    """Rule 10. Returns (status, verified, mins_ago)."""
    ping = (pings or {}).get(shop_id)
    if not ping:
        return "unknown", False, None
    mins_ago = ping.get("mins_ago")
    if ping.get("status") == "closed":
        return "closed", False, mins_ago
    verified = mins_ago is not None and mins_ago <= PING_FRESH_MINS
    return "open", verified, mins_ago


def _heavy_in_window(history, now: datetime) -> int:
    """Rule 6. Heavy meals eaten in the last COOLDOWN_WINDOW_DAYS days."""
    cutoff = (now - timedelta(days=COOLDOWN_WINDOW_DAYS)).date()
    return sum(1 for h in (history or [])
               if h.get("heavy") and h.get("date") and
               datetime.fromisoformat(h["date"]).date() >= cutoff)


def _skip_state(skips: dict, shop_id: str, today):
    """Rule 9. Returns (count, muted, hidden, last_reason)."""
    s = (skips or {}).get(shop_id) or {}
    count = s.get("count", 0)
    muted_until = s.get("muted_until")
    muted = bool(muted_until) and datetime.fromisoformat(muted_until).date() >= today
    hidden = bool(s.get("hidden"))
    return count, muted, hidden, s.get("last_reason")


def _dish_blocked_by_vetoes(dish: dict, user: dict, squad: list, blind: dict | None):
    """Rule 6 (binary vetoes). Returns a reason string or None."""
    veg_required = user.get("veg") or any(m.get("veg") for m in squad or [])
    if blind and blind.get("active") and blind.get("anon_veg"):
        veg_required = True
    if veg_required and not dish.get("veg"):
        return "non-veg, but someone in the group is veg"
    no_fried = user.get("no_deep_fried") or any(m.get("no_deep_fried") for m in squad or [])
    if blind and blind.get("active") and blind.get("anon_no_deep_fried"):
        no_fried = True
    if no_fried and dish.get("fried"):
        return "deep-fried, and deep-fried is vetoed"
    return None


RESERVE_MAX_SHARE = 0.6    # pool mode: reserve <= 60% of safe_today
POOL_CAP_MAX_SHARE = 1.5   # pool mode: cap <= 150% of safe_today


def meal_cap_numbers(money_left: int, days_left: int, now: datetime,
                     meal: str, habits: dict,
                     weekly_pool: bool = False) -> dict:
    """Rules 3+4 maths, shared by decide() and by the store when it
    computes a linked friend's live cap — one formula, two callers.
    Returns safe_today, reserve (effective), habit_reserve (raw),
    reserve_lines, planned_future, pool_cap and the floored cap.

    Legacy mode (weekly_pool=False, scenarios/benchmark): reserve is
    the raw later-meal habit total and meal_cap is exactly
    max(0, safe_today - reserve).

    Weekly-pool mode (live users): the week is one pool, so
      effective_reserve = min(habit_reserve, int(safe_today * 0.6))
        when safe_today > 0 — dinner keeps protected money, but a
        Rs.155 shawarma habit no longer zeroes lunch at Rs.1000/week
        (safe_today Rs.142 -> Rs.85 held, Rs.57 lunch base). At
        safe_today == 0 the raw reserve stands, so shortfall still
        reports honestly and the cap floors at 0.
      planned_future = habit outs still planned after today;
      pool_cap = money_left - planned_future (what today could spend
        while still covering every planned out later this week);
      meal_cap = max(safe_today - effective_reserve,
                     min(pool_cap, int(safe_today * 1.5)))
        clamped to [0, money_left], only when days_left >= 2 and
        money_left > 0. Conserving earlier in the week raises
        money_left, which raises both safe_today and pool_cap, so
        later days visibly get more — that is the rollover.
    """
    days_left = max(1, int(days_left))
    money_left = int(money_left)
    safe_today = max(0, money_left // days_left)
    habits = habits or {}
    habit = habits.get(_weekday_name(now)) or {}
    habit_reserve = 0
    reserve_lines = []
    for lm in [m for m in _meals_left_today(now, meal) if m != meal]:
        if habit.get(f"{lm}_out"):
            typical = int(habit.get(f"{lm}_typical", 0))
            habit_reserve += typical
            reserve_lines.append(f"{lm} (~Rs.{typical})")
    # Habit outs planned on the remaining days after today (rule 5's
    # rest-of-week total; decide() reuses this instead of recomputing).
    planned_future = 0
    for offset in range(1, days_left):
        day_habit = habits.get(_weekday_name(now + timedelta(days=offset))) or {}
        for m in MEAL_ORDER:
            if day_habit.get(f"{m}_out"):
                planned_future += int(day_habit.get(f"{m}_typical", 0))

    reserve = habit_reserve
    pool_cap = None
    meal_cap = max(0, safe_today - reserve)
    if weekly_pool:
        if safe_today > 0:
            reserve = min(habit_reserve, int(safe_today * RESERVE_MAX_SHARE))
        meal_cap = max(0, safe_today - reserve)
        if days_left >= 2 and money_left > 0:
            pool_cap = money_left - planned_future
            meal_cap = max(meal_cap,
                           min(pool_cap, int(safe_today * POOL_CAP_MAX_SHARE)))
            meal_cap = max(0, min(meal_cap, money_left))
    return {"safe_today": safe_today, "reserve": reserve,
            "habit_reserve": habit_reserve,
            "reserve_lines": reserve_lines,
            "planned_future": planned_future, "pool_cap": pool_cap,
            "weekly_pool": bool(weekly_pool),
            "meal_cap": meal_cap}


LEARNED_CAP = 15.0          # total learned adjustment per option, +/-
LEARNED_NOTE_MIN = 4.0      # contribution needed to surface a note

# --- Mess vs outside scoring -------------------------------------------
# Mess base 65: strong (Rs.0, 2 min walk, already paid) but beatable.
# A cheap near outside dish in a healthy week scores ~75-90 and wins;
# the same dish at 90% of a tight cap scores ~55-60 and mess wins.
MESS_BASE_SCORE = 65.0
MESS_SPECIAL_BONUS = 6.0    # biriyani/sadhya/majboos/fish-fry days
MESS_AFTER_OUT_BONUS = 5.0  # ate out last meal -> mess balances week
OUTSIDE_BASE_SCORE = 35.0   # + price (<=40) + walk (<=25) + extras
VARIETY_BONUS = 8.0         # mess repeated -> outside gets a change-up
PRICE_SATURATION_SHARE = 0.5  # at/below half the cap, cheaper earns no more


def _is_special_mess_dish(dish: dict) -> bool:
    """Genuinely attractive mess dishes stay competitive. Proxy from
    the timetable flags: heavy specials (chicken biriyani, sadhya,
    chicken majboos, ghee rice + chicken curry, Sunday ghee rice) and
    fried non-veg specials (Friday fish fry, Tuesday chicken fry).
    Plain meals (kanji, uppumavu, chapati + kadala) and veg-fried
    (chilli gobi) get no bonus."""
    return bool(dish.get("heavy")) or \
        (bool(dish.get("fried")) and not dish.get("veg"))


def _variety_state(history, now: datetime, meal: str, mess_dish_name):
    """Recent-meal variety signals from snapshot history.

    History entries: {date, meal, heavy, cost, shop_id[, dish]}.
    Returns (mess_streak, ate_out_last, repeat_dish):
      mess_streak  consecutive most-recent meals eaten at mess
      ate_out_last most recent meal was outside
      repeat_dish  yesterday's same meal at mess was the same dish
                   name as today's mess dish (needs dish in history;
                   absent dish data -> False, never guessed)
    Entries at/after the current meal slot are ignored (a commit for
    this very meal must not count as "last meal"). No history -> all
    neutral, so scenarios/benchmark are unaffected."""
    entries = []
    for h in history or []:
        if not h.get("date") or h.get("meal") not in MEAL_ORDER:
            continue
        try:
            d = datetime.fromisoformat(h["date"]).date()
        except ValueError:
            continue
        slot = (d, MEAL_ORDER.index(h["meal"]))
        if slot >= (now.date(), MEAL_ORDER.index(meal)):
            continue
        entries.append((slot, h))
    entries.sort(key=lambda e: e[0])
    if not entries:
        return 0, False, False
    streak = 0
    for _, h in reversed(entries):
        if h.get("shop_id") == "mess":
            streak += 1
        else:
            break
    ate_out_last = entries[-1][1].get("shop_id") != "mess"
    yesterday = now.date() - timedelta(days=1)
    repeat = bool(mess_dish_name) and any(
        slot == (yesterday, MEAL_ORDER.index(meal))
        and h.get("shop_id") == "mess"
        and h.get("dish") == mess_dish_name
        for slot, h in entries)
    return streak, ate_out_last, repeat


def _repeat_penalty(history, now: datetime, meal: str,
                    dish_name: str, shop_id: str) -> float:
    """Fallback-only repetition penalty: same dish in the last 3
    meals -12, same shop as the last meal -4. The LLM ranker reasons
    about variety properly; this just stops the deterministic
    fallback crowning yesterday's exact pick again. History without
    dish names (scenarios) can only trigger the shop penalty."""
    entries = []
    for h in history or []:
        if not h.get("date") or h.get("meal") not in MEAL_ORDER:
            continue
        try:
            d = datetime.fromisoformat(h["date"]).date()
        except ValueError:
            continue
        slot = (d, MEAL_ORDER.index(h["meal"]))
        if slot >= (now.date(), MEAL_ORDER.index(meal)):
            continue
        entries.append((slot, h))
    entries.sort(key=lambda e: e[0])
    recent = [h for _, h in entries[-3:]]
    if any(h.get("dish") == dish_name and h.get("shop_id") == shop_id
           for h in recent):
        return -12.0
    if recent and recent[-1].get("shop_id") == shop_id:
        return -4.0
    return 0.0


def _outside_score(landed: int, eff_cap: int, travel_mins: int,
                   dish: dict, user: dict, tight: bool, verified: bool,
                   variety_bonus: float):
    """Outside dish score, 0-100, comparable with mess's 65 base.

      35 base appeal
      + price points, saturating: 40 * (1 - max(landed, cap/2)/cap)
                                     at <=50% of cap +20 (flat — a
                                     Rs.33 combo no longer beats a
                                     Rs.100 biriyani on price alone
                                     when both fit comfortably),
                                     at 70% +12, at 100% +0 — the
                                     steep end is what makes tight
                                     money hand the win back to mess
      + 25 * max(0, 1 - travel/25)  walk: 3 min +22, 12 min +13,
                                     22 min +3 (travel is the actual
                                     journey — auto minutes when the
                                     class check chose auto)
      + 5 light (not heavy, not fried), +5 protein if user wants it
      - 3 tight for class (it still fits — barely), -5 unverified
      + variety bonus (mess repeated), learned adjustment added by
        the caller (bounded +/-15)
    Returns (score_before_learned, parts_dict for the trace)."""
    price_pts = (40.0 * max(0.0, 1 - max(landed, PRICE_SATURATION_SHARE * eff_cap)
                            / eff_cap)
                 if eff_cap > 0 else 0.0)
    walk_pts = 25.0 * max(0.0, 1 - travel_mins / 25)
    parts = {"base": OUTSIDE_BASE_SCORE, "price": round(price_pts, 1),
             "walk": round(walk_pts, 1)}
    score = OUTSIDE_BASE_SCORE + price_pts + walk_pts
    if not dish.get("heavy") and not dish.get("fried"):
        score += 5
        parts["light"] = 5
    if user.get("high_protein") and dish.get("protein"):
        score += 5
        parts["protein"] = 5
    if tight:
        score -= 3
        parts["tight"] = -3
    if not verified:
        score -= 5
        parts["unverified"] = -5
    if variety_bonus:
        score += variety_bonus
        parts["variety"] = variety_bonus
    return score, parts


def _learned_by_kind(learned, weekday: int, meal: str) -> dict:
    """Strongest matching pattern per kind for this weekday+meal.
    A pattern matches when its weekday/meal are unset or equal; ties
    in strength go to the more specific bucket."""
    best: dict[str, dict] = {}
    for p in learned or []:
        if p.get("weekday") is not None and p["weekday"] != weekday:
            continue
        if p.get("meal") is not None and p["meal"] != meal:
            continue
        kind = p.get("kind")
        specificity = (p.get("weekday") is not None) + (p.get("meal") is not None)
        cur = best.get(kind)
        if cur is None or (p.get("strength", 0), specificity) > \
                (cur.get("strength", 0), cur["_specificity"]):
            best[kind] = {**p, "_specificity": specificity}
    return best


def _learned_adjustment(patterns: dict, *, is_mess: bool, shop_id: str,
                        landed_cost: int, travel_mins: int, heavy: bool,
                        eff_cap: int, affinity: dict | None = None):
    """(total_points, [(points, note), ...]) for one option.

    Bounded per signal, then clamped to +/-LEARNED_CAP overall.
    veg_preference / heavy_preference / dinner_out_habit carry no
    score adjustment by design: veg is a veto the user sets
    explicitly, heavy preference must not fight the cooldown, and
    dinner-out acts through the reserve instead."""
    parts: list[tuple[float, str]] = []

    def add(points: float, pattern):
        if pattern is not None and points:
            parts.append((round(points, 2), pattern.get("note", "")))

    fast = patterns.get("prefers_fast")
    if fast:
        add(min(12.0, fast["strength"] * max(0, 15 - travel_mins) * 0.8), fast)
    cheap = patterns.get("prefers_cheap")
    if cheap and not is_mess:
        add(cheap["strength"] * max(0.0, 1 - landed_cost / max(eff_cap, 1)) * 10,
            cheap)
    # shop_affinity is per-shop, so the caller passes the pattern for
    # this option's shop (if any) rather than a strongest-per-kind one.
    if affinity:
        add(min(8.0, 2 * affinity.get("evidence", 0)), affinity)
    if is_mess:
        avoids = patterns.get("avoids_mess")
        if avoids:
            add(-25 * avoids["strength"], avoids)
    else:
        prefers_mess = patterns.get("prefers_mess")
        if prefers_mess:
            add(-10 * prefers_mess["strength"], prefers_mess)
    if heavy:
        aversion = patterns.get("heavy_aversion")
        if aversion:
            add(-12 * aversion["strength"], aversion)

    total = max(-LEARNED_CAP, min(LEARNED_CAP, sum(p for p, _ in parts)))
    return round(total, 2), parts


def decide(snapshot: dict) -> dict:
    """Run all 11 rules over a snapshot. Returns the full decision + trace."""
    now = _parse_dt(snapshot.get("now")) or datetime.now()
    user = snapshot.get("user") or {}
    week = snapshot.get("week") or {}
    history = snapshot.get("history") or []
    mess = snapshot.get("mess") or {}
    squad = snapshot.get("squad") or []
    blind = snapshot.get("blind")
    catalog = snapshot.get("catalog") or []
    pings = snapshot.get("pings") or {}
    habits = snapshot.get("habits") or {}
    skips = snapshot.get("skips") or {}
    learned = snapshot.get("learned") or []
    eating_mins = user.get("eating_mins", DEFAULT_EATING_MINS)
    next_class = _parse_dt(user.get("next_class_at"))

    trace: list[str] = []
    moments = {"cooldown": False, "class_break": False, "group": False,
               "unverified": False, "skip": False, "budget_confidence": False}

    # --- Rule 1: meal routing -------------------------------------------
    meal, is_next, meal_dt = resolve_meal_slot(now)
    if is_next:
        trace.append(
            f"Outside a meal window — deciding for the next meal, "
            f"{WEEKDAY_NAMES[meal_dt.weekday()]} {meal}.")
    else:
        trace.append(f"Current meal by the clock: {meal}.")

    # --- Rules 3 + 4: weekly burn and later-meal reserve ------------------
    allowance = int(week.get("weekly_allowance", 0))
    confirmed = int(week.get("confirmed_spent", 0))
    unconfirmed = int(week.get("unconfirmed", 0))
    days_left = max(1, int(week.get("days_left", 1)))
    money_left = allowance - confirmed - unconfirmed
    weekly_pool = bool(snapshot.get("weekly_pool"))
    cap_numbers = meal_cap_numbers(money_left, days_left, meal_dt, meal, habits,
                                   weekly_pool=weekly_pool)
    safe_today = cap_numbers["safe_today"]
    reserve = cap_numbers["reserve"]
    habit_reserve = cap_numbers["habit_reserve"]
    reserve_lines = cap_numbers["reserve_lines"]
    meal_cap = cap_numbers["meal_cap"]
    shortfall = reserve > safe_today
    if shortfall:
        trace.append(
            f"Shortfall: {', '.join(reserve_lines)} planned for later today, "
            f"but safe today is only Rs.{safe_today} — {meal} cap is Rs.0.")
    elif reserve:
        scaled = (f" (habit Rs.{habit_reserve} scaled to fit the week)"
                  if reserve < habit_reserve else "")
        trace.append(f"Holding back Rs.{reserve} for {', '.join(reserve_lines)} "
                     f"before pricing {meal} (safe today Rs.{safe_today}){scaled}.")
    else:
        trace.append(f"No later out-meal to reserve for — {meal} cap is safe today, Rs.{safe_today}.")
    if weekly_pool and meal_cap > max(0, safe_today - reserve):
        trace.append(
            f"Weekly pool: the rest of the week's planned outs "
            f"(Rs.{cap_numbers['planned_future']}) are covered, so the "
            f"{meal} cap can borrow headroom up to Rs.{meal_cap} "
            f"(safe today Rs.{safe_today}).")
    if unconfirmed > 0:
        moments["budget_confidence"] = True
        trace.append(f"Budget confidence: Rs.{money_left} left, Rs.{unconfirmed} unconfirmed.")

    # --- Rollover: saving early in the week grows later days --------------
    # elapsed_days is derived from days_left (the week model in store:
    # days_left = 7 - calendar days since week_start, floored at 1), so
    # elapsed = 7 - days_left, clamped to 0..6. On the last day (and any
    # day past the week, where days_left stays floored at 1) elapsed
    # freezes at 6 rather than growing without bound.
    elapsed_days = max(0, min(6, 7 - days_left))
    total_spent = confirmed + unconfirmed
    rollover_saved = max(0, round(allowance * elapsed_days / 7) - total_spent)
    flat_daily = allowance // 7 if allowance > 0 else 0
    rollover_note = None
    if rollover_saved >= 50 and safe_today > flat_daily:
        rollover_note = (f"You saved Rs.{rollover_saved} earlier this week, "
                         f"so today's budget is bigger.")
        trace.append(
            f"Rollover: Rs.{rollover_saved} unspent from the first "
            f"{elapsed_days} day(s) lifts safe today to Rs.{safe_today} "
            f"(flat daily share Rs.{flat_daily}).")

    # --- Rule 5: rest-of-week check --------------------------------------
    planned_rest = cap_numbers["planned_future"]
    rest_warning = planned_rest > money_left
    if rest_warning:
        trace.append(f"Rest-of-week warning: planned outs of Rs.{planned_rest} "
                     f"exceed money left (Rs.{money_left}).")

    # --- Rule 6: heavy-meal cooldown --------------------------------------
    heavy_count = _heavy_in_window(history, meal_dt)
    cooldown_active = heavy_count >= COOLDOWN_HEAVY_IN_DAYS
    if cooldown_active:
        moments["cooldown"] = True
        trace.append(f"Heavy-meal cooldown active: {heavy_count} heavy meals "
                     f"in {COOLDOWN_WINDOW_DAYS} days — heavy dishes blocked.")

    # --- Rule 8: group intersection ---------------------------------------
    caps = [("your budget", meal_cap)]
    for m in squad:
        caps.append((m.get("name", "friend"), int(m.get("cap", meal_cap))))
    if blind and blind.get("active"):
        caps.append(("blind session (anonymous)", int(blind.get("anon_min_cap", meal_cap))))
    tightest_name, eff_cap = min(caps, key=lambda c: c[1])
    if len(caps) > 1:
        moments["group"] = True
        trace.append(f"Group intersection: tightest cap is {tightest_name} at Rs.{eff_cap}/head.")
    else:
        trace.append(f"Solo decision — cap is your {meal} cap, Rs.{eff_cap}.")

    # --- Class-break context (rule 7) --------------------------------------
    mins_until_class = None
    if next_class:
        # Departure baseline is the meal itself for a next-meal
        # decision (tomorrow's breakfast is not constrained by a
        # class that ends before it); inside a window it is now.
        baseline = meal_dt if is_next else now
        mins_until_class = int((next_class - baseline).total_seconds() // 60)
        if mins_until_class < 0:
            # A class already over constrains nothing — without this, a
            # stale next_class_at blocks every outside option (the Sunday
            # dinner benchmark case used to pass vacuously because of it).
            mins_until_class = None

    blocked: list[dict] = []
    muted_list: list[dict] = []
    candidates: list[dict] = []

    def class_check(shop: dict):
        """Walk first; auto only when walking misses class but auto fits.
        Returns (ok, tight, spare, mode, travel_mins, fare, note)."""
        if mins_until_class is None:
            return True, False, None, "walk", shop["walk_mins"], 0, ""
        prep = int(shop.get("prep_mins", 0))
        for mode, mins, fare in _travel_options(shop):
            needed = mins + prep + eating_mins
            spare = mins_until_class - needed
            if spare >= 0:
                if spare <= TIGHT_MARGIN_MINS:
                    extra = (f" (auto saves {shop['walk_mins'] - mins} mins)"
                             if mode == "auto" else "")
                    return True, True, spare, mode, mins, fare, \
                        f"Tight: {spare} mins to spare{extra}"
                return True, False, spare, mode, mins, fare, ""
        late = shop["walk_mins"] + prep + eating_mins - mins_until_class
        return False, False, -late, "walk", shop["walk_mins"], 0, \
            f"returns {late} mins late for class"

    # --- Learn & Adapt: strongest matching pattern per signal -----------
    learned_patterns = _learned_by_kind(learned, meal_dt.weekday(), meal)
    affinity_by_shop = {p["shop_id"]: p for p in learned
                        if p.get("kind") == "shop_affinity" and p.get("shop_id")}
    if learned_patterns or affinity_by_shop:
        kinds = sorted(set(learned_patterns) | {"shop_affinity"}
                       if affinity_by_shop else set(learned_patterns))
        trace.append("Learned patterns in play: " + ", ".join(kinds) + ".")

    # --- Variety: has mess repeated enough to want a change? ------------
    mess_dishes = mess.get("dishes") or []
    mess_streak, ate_out_last, repeat_mess_dish = _variety_state(
        history, meal_dt, meal,
        mess_dishes[0]["name"] if mess_dishes else None)
    variety_bonus = VARIETY_BONUS if (mess_streak >= 2 or repeat_mess_dish) else 0.0
    if variety_bonus:
        why = (f"mess for the last {mess_streak} meals" if mess_streak >= 2
               else "same mess dish as yesterday")
        trace.append(f"Variety: {why} — outside options get +{VARIETY_BONUS:.0f}.")

    # --- Rule 2: mess parity (baseline, beatable) --------------------------
    mess_available = bool(mess.get("available")) and bool(mess_dishes)
    mess_option = None
    if mess_available:
        passing = []
        for d in mess_dishes:
            veto = _dish_blocked_by_vetoes(d, user, squad, blind)
            if veto:
                blocked.append({"shop_id": "mess", "shop_name": "Hostel Mess",
                                "dish": d["name"], "why": veto})
                continue
            if cooldown_active and d.get("heavy"):
                blocked.append({"shop_id": "mess", "shop_name": "Hostel Mess",
                                "dish": d["name"], "why": "heavy dish, cooldown active"})
                continue
            passing.append(d)
        if passing:
            special = _is_special_mess_dish(passing[0])
            mess_parts = {"base": MESS_BASE_SCORE}
            mess_score = MESS_BASE_SCORE
            if special:
                mess_score += MESS_SPECIAL_BONUS
                mess_parts["special_dish"] = MESS_SPECIAL_BONUS
            if ate_out_last:
                mess_score += MESS_AFTER_OUT_BONUS
                mess_parts["ate_out_last"] = MESS_AFTER_OUT_BONUS
            adj, parts = _learned_adjustment(
                learned_patterns, is_mess=True, shop_id="mess",
                landed_cost=0, travel_mins=2,
                heavy=bool(passing[0].get("heavy")), eff_cap=eff_cap)
            if adj:
                mess_parts["learned"] = adj
            mess_reasons = ["Rs.0 extra — mess is serving now"]
            if special:
                mess_reasons.append("One of the mess's better meals")
            if ate_out_last:
                mess_reasons.append("You ate out last meal — mess balances the week")
            if shortfall or eff_cap <= 20:
                mess_reasons.append("Money is tight — mess keeps the week in budget")
            mess_option = {
                "type": "mess", "shop_id": "mess", "shop_name": "Hostel Mess",
                "dish": passing[0]["name"], "dish_id": "mess_" + meal,
                "landed_cost": 0, "travel_mins": 2, "travel_mode": "walk",
                "score": max(0.0, min(100.0, round(mess_score + adj, 1))),
                "tight": False, "unverified": False,
                "veg": bool(passing[0].get("veg")),
                "fried": bool(passing[0].get("fried")),
                "heavy": bool(passing[0].get("heavy")),
                "protein": bool(passing[0].get("protein")),
                "reasons": mess_reasons,
                "_score_parts": mess_parts,
            }
            mess_option["_learned_parts"] = parts
    if mess_option is None and mess_available:
        trace.append("Mess is serving but every dish is vetoed or in cooldown.")
    elif not mess_available:
        trace.append("Mess is not serving this meal.")

    # --- Outside options: rules 6, 7, 9, 10 -------------------------------
    for shop in catalog:
        shop_id = shop["id"]
        count, muted, hidden, last_reason = _skip_state(skips, shop_id, meal_dt.date())
        if hidden:
            moments["skip"] = True
            blocked.append({"shop_id": shop_id, "shop_name": shop["name"],
                            "dish": None, "why": "hidden after 3 skips — search to find it again"})
            continue
        if muted:
            moments["skip"] = True
            muted_list.append({"shop_id": shop_id, "shop_name": shop["name"],
                               "muted_until": skips[shop_id].get("muted_until"),
                               "last_reason": last_reason})
            continue
        if not _shop_open(shop, meal, meal_dt):
            blocked.append({"shop_id": shop_id, "shop_name": shop["name"],
                            "dish": None, "why": f"closed for {meal}"})
            continue
        status, verified, mins_ago = _ping_state(pings, shop_id)
        if status == "closed":
            blocked.append({"shop_id": shop_id, "shop_name": shop["name"],
                            "dish": None, "why": "crowd ping says closed"})
            continue
        if not verified:
            moments["unverified"] = True
        travel_mins, fare = None, 0
        ok, tight, spare, travel_mode, travel_mins, fare, note = class_check(shop)
        if not ok:
            moments["class_break"] = True
            blocked.append({"shop_id": shop_id, "shop_name": shop["name"],
                            "dish": None, "why": note})
            continue
        if tight:
            moments["class_break"] = True
        for dish in shop.get("menu", {}).get(meal, []):
            veto = _dish_blocked_by_vetoes(dish, user, squad, blind)
            if veto:
                blocked.append({"shop_id": shop_id, "shop_name": shop["name"],
                                "dish": dish["name"], "why": veto})
                continue
            if cooldown_active and dish.get("heavy"):
                blocked.append({"shop_id": shop_id, "shop_name": shop["name"],
                                "dish": dish["name"],
                                "why": f"heavy dish, cooldown active ({heavy_count} heavy in {COOLDOWN_WINDOW_DAYS}d)"})
                continue
            landed = int(dish["price"]) + fare
            if landed > eff_cap:
                blocked.append({"shop_id": shop_id, "shop_name": shop["name"],
                                "dish": dish["name"],
                                "why": f"Rs.{landed}/head over the Rs.{eff_cap} cap"})
                continue
            score, score_parts = _outside_score(
                landed, eff_cap, travel_mins, dish, user, tight,
                verified, variety_bonus)
            # Learned adjustment last, after every hard rule above has
            # already had its say — it can only reorder survivors.
            adj, learned_parts = _learned_adjustment(
                learned_patterns, is_mess=False, shop_id=shop_id,
                landed_cost=landed, travel_mins=travel_mins,
                heavy=bool(dish.get("heavy")), eff_cap=eff_cap,
                affinity=affinity_by_shop.get(shop_id))
            if adj:
                score_parts["learned"] = adj
            repeat = _repeat_penalty(history, meal_dt, meal,
                                     dish["name"], shop_id)
            if repeat:
                score_parts["repeat"] = repeat
            score = max(0.0, min(100.0, round(score + adj + repeat, 1)))
            reasons = [f"Rs.{landed}/head ({travel_mode})"]
            if eff_cap > 0 and landed <= 0.7 * eff_cap:
                reasons.append(
                    f"Fits comfortably — Rs.{landed} of your Rs.{eff_cap} cap")
            if variety_bonus:
                reasons.append(
                    f"A change from mess ({mess_streak} mess meals in a row)"
                    if mess_streak >= 2 else
                    "A change — same mess dish as yesterday")
            if travel_mode == "auto":
                reasons.append(f"auto saves {shop['walk_mins'] - travel_mins} mins")
            if dish.get("veg"):
                reasons.append("veg")
            if not dish.get("heavy") and not dish.get("fried"):
                reasons.append("light")
            if tight:
                reasons.append(note)
            if not verified:
                reasons.append("Unverified availability" +
                               (f" · last ping {mins_ago}m ago" if mins_ago is not None else " · no recent ping"))
            if count == 1:
                reasons.append("skipped once before — watching it")
            if repeat <= -12:
                reasons.append("You had this recently")
            candidates.append({
                "type": "outside", "shop_id": shop_id, "shop_name": shop["name"],
                "dish": dish["name"], "dish_id": dish["dish_id"],
                "landed_cost": landed, "travel_mins": travel_mins,
                "travel_mode": travel_mode, "score": score,
                "tight": tight, "unverified": not verified,
                "veg": bool(dish.get("veg")), "fried": bool(dish.get("fried")),
                "heavy": bool(dish.get("heavy")),
                "protein": bool(dish.get("protein")),
                "reasons": reasons, "_learned_parts": learned_parts,
                "_score_parts": score_parts,
            })

    candidates.sort(key=lambda c: (-c["score"], c["landed_cost"]))

    # --- Assemble the candidate set + fallback ranking -------------------
    # Every option that survived the guardrails, mess included, in
    # fallback order (score desc, ties to mess, then cheaper first).
    # This pool is the LLM ranker's whole universe: the API layer may
    # reorder it, never extend it. The ranking assembled here is the
    # deterministic fallback, labelled as such in the payload.
    def _parts_str(option):
        return ", ".join(f"{k} {v:+g}" if k != "base" else f"base {v:g}"
                         for k, v in option.get("_score_parts", {}).items())

    pool = list(candidates)
    if mess_option is not None:
        pool.append(mess_option)
    pool.sort(key=lambda c: (-c["score"],
                             0 if c["type"] == "mess" else 1,
                             c["landed_cost"]))

    recommendation = None
    alternatives: list[dict] = []
    if pool:
        recommendation = pool[0]
        alternatives = diversify_alternatives(pool[1:], recommendation)
        if recommendation["type"] == "mess":
            cheapest_out = min((c["landed_cost"] for c in candidates),
                               default=None)
            if cheapest_out is not None:
                recommendation["reasons"].append(
                    f"Saves Rs.{cheapest_out}/head vs the cheapest outside option")
            trace.append(
                f"Mess wins the fallback ranking {recommendation['score']} "
                f"({_parts_str(recommendation)})"
                + (f" vs best outside {candidates[0]['score']} "
                   f"({candidates[0]['shop_name']} — {candidates[0]['dish']}: "
                   f"{_parts_str(candidates[0])})." if candidates else
                   " — no outside option fits every rule."))
        else:
            if mess_option is not None:
                mess_option["reasons"].append(
                    "Mess is still there at Rs.0 if you want to save")
                trace.append(
                    f"Outside pick wins the fallback ranking "
                    f"{recommendation['score']} ({recommendation['shop_name']} "
                    f"— {recommendation['dish']}: "
                    f"{_parts_str(recommendation)}) vs mess "
                    f"{mess_option['score']} ({_parts_str(mess_option)}) — "
                    "mess stays in alternatives as the Rs.0 fallback.")
            trace.append(f"Top outside pick: {recommendation['shop_name']} — "
                         f"{recommendation['dish']}.")
    else:
        trace.append("Nothing fits every rule — mess is out and every outside option is blocked.")

    # Surface why learning mattered, but only when it actually moved
    # the winner: a positive contribution of >= LEARNED_NOTE_MIN.
    # The note lives only in learned_notes (capped at one for the
    # hero payload) — never duplicated into reasons, which the
    # frontend renders alongside it.
    learned_notes: list[str] = []
    if recommendation is not None:
        learned_notes = hero_learned_notes(
            recommendation.get("_learned_parts", []), LEARNED_NOTE_MIN)
        if rollover_note:
            recommendation["reasons"].append(rollover_note)
    for option in ([recommendation] if recommendation else []) + alternatives:
        option["reasons"] = clean_reasons(
            option.get("reasons", []), exclude=learned_notes)
    # Internal pool copies keep the score/learned parts so the API
    # layer can re-derive hero notes if the LLM reorders; the public
    # options never expose underscore fields. The API layer pops the
    # pool before logging/responding.
    candidate_pool = []
    for option in pool:
        copy = dict(option)
        copy["reasons"] = list(option.get("reasons", []))
        candidate_pool.append(copy)
    for option in ([recommendation] if recommendation else []) + alternatives:
        option.pop("_learned_parts", None)
        option.pop("_score_parts", None)

    return {
        "meal": meal,
        "at": now.isoformat(),
        # The meal's own date/weekday: after 22:00 these roll to
        # tomorrow even though `at` is still tonight. Frontend
        # heading must use meal_weekday + meal, never derive the
        # weekday from `at` (that labelled Sunday breakfast as
        # Saturday's).
        "meal_at": meal_dt.isoformat(),
        "meal_date": meal_dt.date().isoformat(),
        "meal_weekday": WEEKDAY_NAMES[meal_dt.weekday()],
        "is_next_meal": is_next,
        "budget": {
            "allowance": allowance, "confirmed_spent": confirmed,
            "unconfirmed": unconfirmed, "money_left": money_left,
            "days_left": days_left, "safe_today": safe_today,
            "reserve_today": reserve, "habit_reserve_today": habit_reserve,
            "meal_cap": meal_cap,
            "weekly_pool": weekly_pool, "pool_cap": cap_numbers["pool_cap"],
            "rollover_saved": rollover_saved,
            "shortfall": shortfall, "rest_of_week_planned": planned_rest,
            "rest_of_week_warning": rest_warning,
        },
        "group": {
            "cap": eff_cap, "tightest": tightest_name,
            "members": [{"name": m.get("name"), "cap": m.get("cap"),
                         "source": m.get("source")} for m in squad],
            "blind": bool(blind and blind.get("active")),
        },
        "cooldown": {"active": cooldown_active, "heavy_in_4_days": heavy_count},
        "recommendation": recommendation,
        "alternatives": alternatives,
        # Ranking provenance: the engine's own ranking is always the
        # deterministic fallback; the API layer upgrades this to "ai"
        # only when a validated LLM ranking was actually applied.
        "ranking_source": "fallback",
        "ai_reasons": {},
        "mess_note": None,
        "_candidate_pool": candidate_pool,
        "_rollover_note": rollover_note,
        "learned_notes": learned_notes,
        "blocked": blocked,
        "muted": muted_list,
        "trace": trace,
        "moments": moments,
    }
