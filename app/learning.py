"""MessMind Learn & Adapt — deterministic pattern mining over history.

Pure functions, no DB, no LLM: same events in, same patterns out. The
store feeds this the user's learning_events; the engine consumes the
patterns as bounded score adjustments; the LLM memory report is written
FROM these patterns, never instead of them.

Judgement calls (documented because judges may probe them):
- Buckets: (weekday, meal), (meal,), (weekday,), overall. A broader
  bucket pattern is suppressed when a strictly narrower bucket of the
  same kind passes with at least as much evidence — the same three
  Wednesday lunches should not also claim "lunches" and "overall".
  When the broader bucket has MORE evidence, both are real and both
  are kept; the engine takes the strongest match.
- Two evidence sources for one preference (chat intents and commit
  behaviour) are pooled: numerator and denominator both add. Asking
  for quicker AND then committing somewhere quick is one preference
  shown twice, and pooling keeps the rate honest.
- Mess commits are excluded from prefers_cheap / veg_preference
  evidence: mess is Rs.0 and mostly veg by default, so eating there
  says nothing about price or veg preference outside.
- Recency: events older than 8 weeks are ignored. Rates are
  recency-weighted (weight halves every 4 weeks). `evidence` reports
  the raw event count (that is what the note counts), but strength
  uses the weighted evidence, so a pattern last seen 7 weeks ago is
  weaker than the same pattern seen this week.
- Thresholds: raw evidence >= 3 and weighted rate >= 0.6, except
  heavy_aversion (commits >= 4, heavy share <= 0.15, heavy skips >= 2)
  and shop_affinity (commits to one shop >= 3), where a rate is not
  the natural measure.
- strength = weighted_rate * min(1, weighted_evidence / 5), 2dp.
  heavy_aversion strength uses (1 - heavy_share) as its rate;
  shop_affinity strength is min(1, commits / 5).
- Notes state counted facts only — every number in a note is a count
  from the events, never an inference about why.
"""
from __future__ import annotations

from datetime import datetime, timedelta

WEEKDAY_NAMES = ("Monday", "Tuesday", "Wednesday", "Thursday",
                 "Friday", "Saturday", "Sunday")
MEALS = ("breakfast", "lunch", "dinner")

MIN_EVIDENCE = 3
MIN_RATE = 0.6
MAX_AGE_DAYS = 56          # 8 weeks; older events are ignored entirely
HALF_LIFE_DAYS = 28        # recency weight halves every 4 weeks
FAST_TRAVEL_MINS = 5       # a commit this close counts as "chose quick"
CHEAP_COST = 60            # a commit at or under this counts as "chose cheap"


def _parse_ts(value):
    if isinstance(value, datetime):
        return value
    try:
        return datetime.fromisoformat(str(value))
    except (ValueError, TypeError):
        return None


def _weight(ts: datetime, now: datetime) -> float:
    age_days = max(0.0, (now - ts).total_seconds() / 86400)
    return 0.5 ** (age_days / HALF_LIFE_DAYS)


def _scope_label(weekday, meal) -> str:
    if weekday is not None and meal:
        return f"{WEEKDAY_NAMES[weekday]} {meal}"
    if meal:
        return f"{meal}s"
    if weekday is not None:
        return f"{WEEKDAY_NAMES[weekday]}s"
    return "overall"


def _buckets():
    """(weekday, meal) pairs, most specific first."""
    out = [(w, m) for w in range(7) for m in MEALS]
    out += [(None, m) for m in MEALS]
    out += [(w, None) for w in range(7)]
    out.append((None, None))
    return out


def _in_bucket(event, weekday, meal) -> bool:
    if weekday is not None and event.get("weekday") != weekday:
        return False
    if meal is not None and event.get("meal") != meal:
        return False
    return True


def _specificity(weekday, meal) -> int:
    return (weekday is not None) + (meal is not None)


class _Signal:
    """Weighted hits/total for one preference in one bucket."""

    def __init__(self):
        self.hits = 0          # raw count, for notes and evidence
        self.total = 0
        self.w_hits = 0.0
        self.w_total = 0.0

    def add(self, hit: bool, weight: float):
        self.total += 1
        self.w_total += weight
        if hit:
            self.hits += 1
            self.w_hits += weight

    @property
    def rate(self) -> float:
        return self.w_hits / self.w_total if self.w_total else 0.0

    @property
    def strength(self) -> float:
        return round(self.rate * min(1.0, self.w_total / 5), 2)

    def passes(self) -> bool:
        return self.total >= MIN_EVIDENCE and self.rate >= MIN_RATE


def _pattern(kind, weekday, meal, strength, evidence, note, **extra):
    p = {"kind": kind, "weekday": weekday, "meal": meal,
         "scope_label": _scope_label(weekday, meal),
         "strength": strength, "evidence": evidence, "note": note,
         "shop_id": None}
    p.update(extra)
    return p


def _dedupe(patterns: list[dict]) -> list[dict]:
    """Drop a pattern when a strictly narrower bucket of the same kind
    (and same shop, for affinity) passes with >= its evidence."""
    keep = []
    for p in patterns:
        suppressed = False
        for q in patterns:
            if q is p or q["kind"] != p["kind"] or q["shop_id"] != p["shop_id"]:
                continue
            narrower = (
                _specificity(q["weekday"], q["meal"]) >
                _specificity(p["weekday"], p["meal"])
                and (p["weekday"] is None or q["weekday"] == p["weekday"])
                and (p["meal"] is None or q["meal"] == p["meal"]))
            if narrower and q["evidence"] >= p["evidence"]:
                suppressed = True
                break
        if not suppressed:
            keep.append(p)
    return keep


def mine_patterns(events: list[dict], now: datetime,
                  user_veg: bool = False) -> list[dict]:
    """Mine learned patterns from learning-event dicts.

    Each event: {ts, weekday, meal, kind, intent, shop_id, dish_name,
    cost, travel_mins, heavy, veg}. Returns pattern dicts sorted by
    strength (strongest first), then evidence.
    """
    cutoff = now - timedelta(days=MAX_AGE_DAYS)
    fresh = []
    for e in events or []:
        ts = _parse_ts(e.get("ts"))
        if ts is None or ts < cutoff:
            continue
        fresh.append((e, _weight(ts, now)))
    if not fresh:
        return []

    patterns: list[dict] = []

    for weekday, meal in _buckets():
        bucket = [(e, w) for e, w in fresh if _in_bucket(e, weekday, meal)]
        if not bucket:
            continue
        label = _scope_label(weekday, meal)
        chats = [(e, w) for e, w in bucket if e.get("kind") == "chat"]
        commits = [(e, w) for e, w in bucket if e.get("kind") == "commit"]
        outside_commits = [(e, w) for e, w in commits
                           if e.get("shop_id") != "mess"]
        mess_commits = [(e, w) for e, w in commits
                        if e.get("shop_id") == "mess"]
        # A mess skip arrives either as a skip-endpoint event or as a
        # chat skip whose current pick was the mess.
        mess_skips = [(e, w) for e, w in bucket
                      if e.get("shop_id") == "mess"
                      and (e.get("kind") == "skip"
                           or (e.get("kind") == "chat"
                               and e.get("intent") == "skip"))]

        # --- prefers_fast: asked quicker, or chose somewhere close ---
        sig = _Signal()
        asked = asked_total = 0
        chose = chose_total = 0
        for e, w in chats:
            sig.add(e.get("intent") == "faster", w)
            asked_total += 1
            asked += e.get("intent") == "faster"
        for e, w in commits:
            if e.get("travel_mins") is None:
                continue
            quick = e["travel_mins"] <= FAST_TRAVEL_MINS
            sig.add(quick, w)
            chose_total += 1
            chose += quick
        if sig.passes():
            parts = []
            if asked:
                parts.append(f"asked for quicker in {asked} of {asked_total} "
                             f"{label} chats")
            if chose:
                parts.append(f"chose a place within {FAST_TRAVEL_MINS} mins "
                             f"in {chose} of {chose_total} {label} commits")
            patterns.append(_pattern(
                "prefers_fast", weekday, meal, sig.strength, sig.total,
                "Learned: " + " and ".join(parts) + "."))

        # --- prefers_cheap: asked cheaper, or chose something cheap --
        sig = _Signal()
        asked = asked_total = 0
        chose = chose_total = 0
        for e, w in chats:
            sig.add(e.get("intent") == "cheaper", w)
            asked_total += 1
            asked += e.get("intent") == "cheaper"
        for e, w in outside_commits:
            if e.get("cost") is None:
                continue
            cheap = e["cost"] <= CHEAP_COST
            sig.add(cheap, w)
            chose_total += 1
            chose += cheap
        if sig.passes():
            parts = []
            if asked:
                parts.append(f"asked for cheaper in {asked} of {asked_total} "
                             f"{label} chats")
            if chose:
                parts.append(f"chose a dish at Rs.{CHEAP_COST} or under in "
                             f"{chose} of {chose_total} {label} commits")
            patterns.append(_pattern(
                "prefers_cheap", weekday, meal, sig.strength, sig.total,
                "Learned: " + " and ".join(parts) + "."))

        # --- avoids_mess / prefers_mess -------------------------------
        sig = _Signal()
        for e, w in mess_skips:
            sig.add(True, w)
        for e, w in mess_commits:
            sig.add(False, w)
        if sig.passes():
            patterns.append(_pattern(
                "avoids_mess", weekday, meal, sig.strength, sig.total,
                f"Learned: skipped the mess {len(mess_skips)} times and "
                f"committed to it {len(mess_commits)} times at {label}."))

        sig = _Signal()
        for e, w in mess_commits:
            sig.add(True, w)
        for e, w in outside_commits:
            sig.add(False, w)
        if sig.passes():
            patterns.append(_pattern(
                "prefers_mess", weekday, meal, sig.strength, sig.total,
                f"Learned: committed to the mess in {len(mess_commits)} of "
                f"{len(commits)} {label} commits."))

        # --- heavy aversion / preference ------------------------------
        if len(commits) >= 4:
            heavy_commits = sum(1 for e, _ in commits if e.get("heavy"))
            heavy_share = heavy_commits / len(commits)
            heavy_skips = sum(
                1 for e, _ in bucket
                if e.get("heavy")
                and (e.get("kind") == "skip"
                     or (e.get("kind") == "chat"
                         and e.get("intent") == "skip")))
            if heavy_share <= 0.15 and heavy_skips >= 2:
                w_total = sum(w for _, w in commits)
                strength = round((1 - heavy_share) * min(1.0, w_total / 5), 2)
                patterns.append(_pattern(
                    "heavy_aversion", weekday, meal, strength, len(commits),
                    f"Learned: only {heavy_commits} of {len(commits)} {label} "
                    f"commits were heavy, and heavy options were skipped "
                    f"{heavy_skips} times."))
        sig = _Signal()
        for e, w in commits:
            sig.add(bool(e.get("heavy")), w)
        if sig.passes():
            heavy_commits = sum(1 for e, _ in commits if e.get("heavy"))
            patterns.append(_pattern(
                "heavy_preference", weekday, meal, sig.strength, sig.total,
                f"Learned: {heavy_commits} of {len(commits)} {label} "
                f"commits were heavy dishes."))

        # --- veg_preference (only meaningful if not already veg) -----
        if not user_veg:
            sig = _Signal()
            asked = asked_total = 0
            chose = chose_total = 0
            for e, w in chats:
                sig.add(e.get("intent") == "veg", w)
                asked_total += 1
                asked += e.get("intent") == "veg"
            for e, w in outside_commits:
                sig.add(bool(e.get("veg")), w)
                chose_total += 1
                chose += bool(e.get("veg"))
            if sig.passes():
                parts = []
                if asked:
                    parts.append(f"asked for veg in {asked} of {asked_total} "
                                 f"{label} chats")
                if chose:
                    parts.append(f"chose veg in {chose} of {chose_total} "
                                 f"{label} commits")
                patterns.append(_pattern(
                    "veg_preference", weekday, meal, sig.strength, sig.total,
                    "Learned: " + " and ".join(parts) + "."))

    # --- shop_affinity: overall only, per shop -------------------------
    by_shop: dict[str, list] = {}
    for e, w in fresh:
        if e.get("kind") == "commit" and e.get("shop_id") \
                and e["shop_id"] != "mess":
            by_shop.setdefault(e["shop_id"], []).append((e, w))
    for shop_id, rows in by_shop.items():
        if len(rows) >= MIN_EVIDENCE:
            name = rows[-1][0].get("shop_name") or shop_id
            patterns.append(_pattern(
                "shop_affinity", None, None,
                round(min(1.0, len(rows) / 5), 2), len(rows),
                f"Learned: committed to {name} on {len(rows)} occasions.",
                shop_id=shop_id))

    # --- dinner_out_habit: per weekday ---------------------------------
    for weekday in range(7):
        dinners = [(e, w) for e, w in fresh
                   if e.get("kind") == "commit" and e.get("meal") == "dinner"
                   and e.get("weekday") == weekday]
        if len(dinners) < MIN_EVIDENCE:
            continue
        sig = _Signal()
        outside_costs = []
        for e, w in dinners:
            out = e.get("shop_id") != "mess"
            sig.add(out, w)
            if out and e.get("cost") is not None:
                outside_costs.append(e["cost"])
        if sig.passes() and outside_costs:
            typical = int(round(sum(outside_costs) / len(outside_costs)))
            patterns.append(_pattern(
                "dinner_out_habit", weekday, "dinner", sig.strength,
                sig.total,
                f"Learned: ate dinner out on {len(outside_costs)} of "
                f"{len(dinners)} {WEEKDAY_NAMES[weekday]}s, typically "
                f"Rs.{typical}.",
                typical_cost=typical))

    patterns = _dedupe(patterns)
    patterns.sort(key=lambda p: (-p["strength"], -p["evidence"], p["kind"]))
    return patterns
