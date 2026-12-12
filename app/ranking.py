"""LLM ranking inside deterministic guardrails.

The engine (app/engine.py) decides what is *allowed*: budget cap,
vetoes, cooldown, group cap, opening hours, class feasibility and
skip mutes produce a candidate set, and nothing outside that set can
ever be recommended. This module is the other half: it prefilters
the candidates for the LLM prompt, validates whatever the model
returns against the candidate set, applies a validated ranking to
the decision, and caches validated rankings so page reloads do not
re-call the model.

Trust rules, enforced here rather than asked of the model:
  - every ranked dish_id must be in the candidate set the model saw;
    a hallucinated hero invalidates the whole ranking (fallback),
    hallucinated alternatives are dropped;
  - prices/costs always come from the catalog candidate objects,
    never from model text;
  - duplicates are dropped;
  - alternatives are diversified server-side (max 2 per shop, mess
    always present when it is not the hero, cheapest outside option
    always retained so chat "cheaper" stays honest);
  - only validated AI rankings are cached — a fallback caused by a
    model outage is never cached, so the next load retries the model.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timedelta

PREFILTER_LIMIT = 14        # candidates shown to the LLM
MAX_ALTERNATIVES_PER_SHOP = 2
CACHE_TTL_MINS = 30
REASON_MAX_LEN = 160


# ---------------------------------------------------------------- prefilter
def prefilter_candidates(pool: list[dict], limit: int = PREFILTER_LIMIT) -> list[dict]:
    """Top `limit` candidates by fallback score (pool arrives in
    fallback order), diversified to at most 3 per shop so the model
    sees genuinely different options instead of eight canteen combos,
    always including mess, the cheapest outside option, and one treat
    option (the priciest allowed outside dish — the thing a healthy
    pool might splurge on) when they exist. Mandatory picks replace
    the lowest-ranked non-mandatory picks, so the prompt stays
    bounded."""
    if len(pool) <= limit:
        return list(pool)
    selected: list[dict] = []
    per_shop: dict[str, int] = {}
    skipped: list[dict] = []
    for cand in pool:
        if len(selected) >= limit:
            break
        if per_shop.get(cand.get("shop_id"), 0) >= 3:
            skipped.append(cand)
            continue
        selected.append(cand)
        per_shop[cand.get("shop_id")] = per_shop.get(cand.get("shop_id"), 0) + 1
    for cand in skipped:  # fewer than `limit` shops: fill by score
        if len(selected) >= limit:
            break
        selected.append(cand)
    selected_ids = {c["dish_id"] for c in selected}
    outside = [c for c in pool if c.get("type") != "mess"]
    mandatory = []
    mess = next((c for c in pool if c.get("type") == "mess"), None)
    if mess:
        mandatory.append(mess)
    if outside:
        mandatory.append(min(outside, key=lambda c: c["landed_cost"]))
        mandatory.append(max(outside, key=lambda c: (c["landed_cost"],
                                                      c.get("score", 0))))
    mandatory_ids = {c["dish_id"] for c in mandatory}
    for cand in mandatory:
        if cand["dish_id"] in selected_ids:
            continue
        # Evict the lowest-ranked selected candidate that is not
        # itself mandatory.
        for i in range(len(selected) - 1, -1, -1):
            if selected[i]["dish_id"] not in mandatory_ids:
                selected_ids.discard(selected[i]["dish_id"])
                selected[i] = cand
                selected_ids.add(cand["dish_id"])
                break
    order = {c["dish_id"]: i for i, c in enumerate(pool)}
    return sorted(selected, key=lambda c: order[c["dish_id"]])


# ---------------------------------------------------------------- context
def _history_lines(history: list, limit: int = 10) -> list[dict]:
    """Last `limit` meals, oldest first, compact for the prompt."""
    meal_order = {"breakfast": 0, "lunch": 1, "dinner": 2}
    entries = [h for h in history or [] if h.get("date")]
    entries.sort(key=lambda h: (h["date"], meal_order.get(h.get("meal"), 9)))
    return [{"date": h["date"], "meal": h.get("meal"),
             "dish": h.get("dish"), "shop_id": h.get("shop_id"),
             "cost": h.get("cost"), "heavy": bool(h.get("heavy"))}
            for h in entries[-limit:]]


def build_ranking_context(decision: dict, snapshot: dict,
                          memory_report: str | None = None) -> dict:
    """Everything the ranker may reason about — and nothing it may
    invent beyond. Numbers come from the engine's budget block."""
    # Weekday of the MEAL, not the request: Saturday 22:51 deciding
    # Sunday breakfast must reason (and cache) as Sunday.
    now = datetime.fromisoformat(
        decision.get("meal_at") or decision["at"])
    budget = decision.get("budget", {})
    user = snapshot.get("user") or {}
    mess = next((c for c in decision.get("_candidate_pool", [])
                 if c.get("type") == "mess"), None)
    ctx = {
        "weekday": ["monday", "tuesday", "wednesday", "thursday",
                    "friday", "saturday", "sunday"][now.weekday()],
        "meal_date": decision.get("meal_date") or now.date().isoformat(),
        "meal": decision.get("meal"),
        "is_next_meal": decision.get("is_next_meal"),
        "mess_dish_today": mess["dish"] if mess else None,
        "budget": {
            "money_left": budget.get("money_left"),
            "days_left": budget.get("days_left"),
            "safe_today": budget.get("safe_today"),
            "meal_cap_per_head": decision.get("group", {}).get("cap"),
            "rollover_saved": budget.get("rollover_saved"),
            "shortfall": budget.get("shortfall"),
        },
        "cooldown_active": decision.get("cooldown", {}).get("active"),
        "recent_history": _history_lines(snapshot.get("history") or []),
        "learned_patterns": [
            {"kind": p.get("kind"), "note": p.get("note")}
            for p in snapshot.get("learned") or [] if p.get("note")],
        "preferences": {
            "veg": bool(user.get("veg")),
            "no_deep_fried": bool(user.get("no_deep_fried")),
            "high_protein": bool(user.get("high_protein")),
            "heavy_frequency": user.get("heavy_frequency"),
        },
        "squad": decision.get("group", {}).get("members", []),
        "blind_session": decision.get("group", {}).get("blind", False),
    }
    if memory_report:
        ctx["memory_report"] = memory_report
    return ctx


def candidate_for_prompt(cand: dict) -> dict:
    """One candidate as the model sees it. No fallback score: the
    model should reason about the meal, not anchor on our weights.
    Costs are catalog facts it may quote but never alter."""
    return {
        "dish_id": cand["dish_id"], "dish": cand["dish"],
        "shop": cand["shop_name"], "type": cand.get("type"),
        "landed_cost": cand["landed_cost"],
        "travel_mins": cand.get("travel_mins"),
        "travel_mode": cand.get("travel_mode"),
        "veg": cand.get("veg"), "fried": cand.get("fried"),
        "heavy": cand.get("heavy"), "protein": cand.get("protein"),
        "tight_for_class": cand.get("tight"),
        "unverified_availability": cand.get("unverified"),
    }


# ---------------------------------------------------------------- validation
def _clean_reason(raw) -> str:
    if not isinstance(raw, str):
        return ""
    return " ".join(raw.split())[:REASON_MAX_LEN].strip()


def validate_ranking(raw, allowed_ids: set) -> dict | None:
    """Validate a model ranking against the candidate set it saw.

    Returns {"ranked": [{"dish_id", "reason"}], "mess_note": str|None}
    or None when the ranking cannot be trusted: not a dict, empty, or
    the hero dish_id is not an allowed candidate. Later invalid ids
    and duplicates are dropped, never repaired by guessing."""
    if not isinstance(raw, dict):
        return None
    ranked_raw = raw.get("ranked")
    if not isinstance(ranked_raw, list) or not ranked_raw:
        return None
    ranked = []
    seen = set()
    for item in ranked_raw:
        if isinstance(item, str):
            dish_id, reason = item, ""
        elif isinstance(item, dict):
            dish_id, reason = item.get("dish_id"), _clean_reason(item.get("reason"))
        else:
            continue
        if dish_id not in allowed_ids:
            if not ranked:
                return None  # hallucinated hero — trust nothing
            continue
        if dish_id in seen:
            continue
        seen.add(dish_id)
        ranked.append({"dish_id": dish_id, "reason": reason})
    if not ranked:
        return None
    mess_note = _clean_reason(raw.get("mess_note")) or None
    return {"ranked": ranked, "mess_note": mess_note}


# ---------------------------------------------------------------- presentation
MAX_REASONS = 3
MAX_HERO_LEARNED_NOTES = 1


def normalize_learned_note(note: str) -> str:
    """One canonical 'Learned:' prefix, however the note arrived.

    The API owns the prefix; the frontend renders notes verbatim and
    must not add its own (that produced 'Learned: Learned: ...')."""
    text = (note or "").strip()
    while text.lower().startswith("learned:"):
        text = text[len("learned:"):].strip()
    return f"Learned: {text}" if text else ""


def hero_learned_notes(learned_parts, min_points: float) -> list[str]:
    """The single strongest learned note for the hero payload.

    The full pattern list stays on the profile learned endpoint; the
    hero card gets one line, not a wall of text."""
    ranked = sorted(
        ((points, normalize_learned_note(note))
         for points, note in (learned_parts or [])
         if points >= min_points and note),
        key=lambda p: -p[0])
    notes: list[str] = []
    for _points, note in ranked:
        if note and note not in notes:
            notes.append(note)
        if len(notes) >= MAX_HERO_LEARNED_NOTES:
            break
    return notes


def _reason_rank(reason: str) -> tuple[int, int]:
    """Display priority: price/mess first, balance/cooldown warnings
    next, rollover/budget after, nice-to-haves last."""
    low = reason.lower()
    if low.startswith("rs.") or low.startswith("mess is still there"):
        return (0, 0)
    if any(k in low for k in ("ate out last meal", "change from mess",
                              "change —", "tight:", "unverified",
                              "skipped once", "had this recently",
                              "cooldown")):
        return (1, 0)
    if "saved rs." in low and "earlier this week" in low:
        return (2, 0)                      # rollover
    if "money is tight" in low or "fits comfortably" in low:
        return (2, 1)                      # budget
    return (3, 0)                          # special/saves/veg/light/…


def clean_reasons(reasons, exclude=()) -> list[str]:
    """Dedupe, drop learned notes (they live only in learned_notes),
    order by importance, cap at MAX_REASONS."""
    excluded = {normalize_learned_note(n) for n in (exclude or [])}
    seen: set[str] = set()
    kept: list[str] = []
    for reason in reasons or []:
        text = (reason or "").strip()
        if not text or text in seen:
            continue
        if text.lower().startswith("learned:"):
            continue
        if normalize_learned_note(text) in excluded:
            continue
        seen.add(text)
        kept.append(text)
    kept.sort(key=_reason_rank)            # stable: keeps input order
    return kept[:MAX_REASONS]


def clean_decision_text(decision: dict) -> dict:
    """Final payload hygiene for whichever ranking was applied:
    learned_notes capped + single-prefixed, every option's reasons
    deduped against them and capped."""
    notes: list[str] = []
    for note in decision.get("learned_notes", []) or []:
        text = normalize_learned_note(note)
        if text and text not in notes:
            notes.append(text)
    decision["learned_notes"] = notes[:MAX_HERO_LEARNED_NOTES]
    options = ([decision["recommendation"]]
               if decision.get("recommendation") else []) \
        + decision.get("alternatives", [])
    for option in options:
        option["reasons"] = clean_reasons(
            option.get("reasons", []), exclude=decision["learned_notes"])
    return decision


def diversify_alternatives(ordered: list[dict], hero: dict | None) -> list[dict]:
    """Max 2 alternatives per shop; mess always present when it is an
    allowed candidate and not the hero; cheapest outside option always
    retained (chat "cheaper" must stay honest). `ordered` is the
    full non-hero candidate list in ranking order."""
    kept: list[dict] = []
    per_shop: dict[str, int] = {}
    for cand in ordered:
        shop = cand.get("shop_id")
        if per_shop.get(shop, 0) >= MAX_ALTERNATIVES_PER_SHOP:
            continue
        kept.append(cand)
        per_shop[shop] = per_shop.get(shop, 0) + 1
    kept_ids = {c["dish_id"] for c in kept}
    # Mess guarantee (its shop is unique, so the cap cannot drop it;
    # this guards future truncation changes).
    mess = next((c for c in ordered if c.get("type") == "mess"), None)
    if mess is not None and mess["dish_id"] not in kept_ids:
        kept.append(mess)
        kept_ids.add(mess["dish_id"])
    # Cheapest-outside guarantee.
    outside = [c for c in ordered if c.get("type") != "mess"]
    if outside:
        cheapest = min(outside, key=lambda c: c["landed_cost"])
        if cheapest["dish_id"] not in kept_ids:
            same_shop = [c for c in kept
                         if c.get("shop_id") == cheapest.get("shop_id")]
            if same_shop:
                kept.remove(same_shop[-1])
            kept.append(cheapest)
    return kept


def _public_copy(option: dict) -> dict:
    out = {k: v for k, v in option.items() if not k.startswith("_")}
    out["reasons"] = clean_reasons(option.get("reasons", []))
    return out


def _fix_mess_reasons(decision: dict, pool: list[dict]) -> None:
    """The mess option's savings/fallback line depends on whether it
    headlines; recompute it for whichever ranking was applied."""
    options = ([decision["recommendation"]] if decision.get("recommendation")
               else []) + decision.get("alternatives", [])
    mess = next((o for o in options if o.get("type") == "mess"), None)
    if mess is None:
        return
    mess["reasons"] = [r for r in mess["reasons"]
                       if not r.startswith("Saves Rs.")
                       and not r.startswith("Mess is still there")]
    if decision.get("recommendation") is mess:
        cheapest = min((c["landed_cost"] for c in pool
                        if c.get("type") != "mess"), default=None)
        if cheapest is not None:
            mess["reasons"].append(
                f"Saves Rs.{cheapest}/head vs the cheapest outside option")
    else:
        mess["reasons"].append(
            "Mess is still there at Rs.0 if you want to save")


def _finish_hero(decision: dict, hero_pool_option: dict) -> None:
    """Learned notes + rollover line for whichever hero won, from the
    hero's own learned contributions (engine strips these from the
    public fallback options; the pool copies retain them)."""
    from .engine import LEARNED_NOTE_MIN
    # Learned notes live only in learned_notes — never duplicated
    # into hero reasons (the frontend renders both).
    decision["learned_notes"] = hero_learned_notes(
        hero_pool_option.get("_learned_parts", []), LEARNED_NOTE_MIN)
    hero = decision["recommendation"]
    rollover = decision.pop("_rollover_note", None)
    reasons = list(hero.get("reasons", []))
    if rollover and rollover not in reasons:
        reasons.append(rollover)
    hero["reasons"] = clean_reasons(
        reasons, exclude=decision["learned_notes"])


def apply_ranking(decision: dict, pool: list[dict], validated: dict,
                  from_cache: bool = False) -> dict:
    """Apply a validated LLM ranking to the decision in place.

    Ranked candidates come first in model order; any candidate the
    model did not rank follows in fallback order. Alternatives are
    diversified. Costs/flags are the catalog objects' own — the model
    contributed order and reasons only."""
    by_id = {c["dish_id"]: c for c in pool}
    ranked_ids = [r["dish_id"] for r in validated["ranked"]
                  if r["dish_id"] in by_id]
    ordered_pool = [by_id[i] for i in ranked_ids] + \
        [c for c in pool if c["dish_id"] not in set(ranked_ids)]
    hero_pool = ordered_pool[0]
    hero = _public_copy(hero_pool)
    alternatives = [_public_copy(c) for c in
                    diversify_alternatives(ordered_pool[1:], hero_pool)]
    # Reasons are model text: keep one only if every rupee amount it
    # quotes is that dish's catalog landed cost (or Rs.0 mess). A
    # reason quoting an invented price is dropped, not displayed.
    ai_reasons = {}
    for r in validated["ranked"]:
        if not r["reason"]:
            continue
        amounts = {int(x) for x in
                   re.findall(r"(?:Rs\.?|₹)\s*(\d+)", r["reason"])}
        if amounts <= {by_id[r["dish_id"]]["landed_cost"], 0}:
            ai_reasons[r["dish_id"]] = r["reason"]
    for option in [hero] + alternatives:
        if option["dish_id"] in ai_reasons:
            option["ai_reason"] = ai_reasons[option["dish_id"]]
    decision["recommendation"] = hero
    decision["alternatives"] = alternatives
    decision["ranking_source"] = "ai"
    decision["ai_reasons"] = ai_reasons
    mess_note = validated.get("mess_note")
    if mess_note:
        amounts = {int(x) for x in
                   re.findall(r"(?:Rs\.?|₹)\s*(\d+)", mess_note)}
        if not amounts <= {0, hero["landed_cost"]}:
            mess_note = None
    decision["mess_note"] = mess_note
    _fix_mess_reasons(decision, pool)
    _finish_hero(decision, hero_pool)
    clean_decision_text(decision)
    decision.setdefault("trace", []).append(
        "AI ranker ordered the guardrail-approved candidates"
        + (" (cached ranking)" if from_cache else "")
        + f": hero {hero['shop_name']} — {hero['dish']}."
        + (f" Mess note: {decision['mess_note']}" if decision["mess_note"]
           else ""))
    return decision


def apply_fallback(decision: dict, why: str) -> dict:
    """Label the engine's deterministic ranking as what it is. The
    fallback is real (guardrails + score), never dressed as AI."""
    decision["ranking_source"] = "fallback"
    decision["ai_reasons"] = {}
    decision["mess_note"] = None
    decision.pop("_rollover_note", None)
    clean_decision_text(decision)
    decision.setdefault("trace", []).append(
        f"Deterministic fallback ranking used ({why}).")
    return decision


# ---------------------------------------------------------------- cache
def cache_key(user_id: str, decision: dict, context: dict,
              candidates: list[dict]) -> str:
    """Hash of everything that could change the right ranking: user,
    date, meal, candidate set (ids + costs), history and context."""
    payload = {
        "user": user_id,
        # Rolled meal date, not request date: Saturday dinner and
        # the Sunday breakfast decided later that night never share
        # a cache entry, and Saturday-night/Sunday-morning decisions
        # for the same Sunday breakfast do.
        "date": decision.get("meal_date")
                or str(decision.get("at", ""))[:10],
        "meal": decision.get("meal"),
        "candidates": [[c["dish_id"], c["landed_cost"], c["shop_id"]]
                       for c in candidates],
        "context": context,
    }
    blob = json.dumps(payload, sort_keys=True, default=str)
    return hashlib.sha256(blob.encode()).hexdigest()


def cache_get(db, key: str, now: datetime, allowed_ids: set) -> dict | None:
    """Validated cached ranking, or None on miss/expiry/corruption.
    Re-validated against today's candidate set before use."""
    from . import store
    row = db.query(store.RankingCache).filter_by(cache_key=key).first()
    if row is None:
        return None
    try:
        created = datetime.fromisoformat(row.created_at)
    except (TypeError, ValueError):
        return None
    if now - created > timedelta(minutes=CACHE_TTL_MINS):
        return None
    try:
        raw = json.loads(row.ranking_json)
    except (TypeError, ValueError):
        return None
    return validate_ranking(raw, allowed_ids)


def cache_put(db, key: str, user_id: str, validated: dict,
              now: datetime) -> None:
    """Store a validated AI ranking. Best-effort: a cache write must
    never break the decision that produced it."""
    from . import store
    try:
        row = db.query(store.RankingCache).filter_by(cache_key=key).first()
        if row is None:
            row = store.RankingCache(cache_key=key, user_id=user_id)
            db.add(row)
        row.ranking_json = json.dumps(validated)
        row.created_at = now.isoformat()
        db.commit()
    except Exception:  # noqa: BLE001 - cache is never load-bearing
        try:
            db.rollback()
        except Exception:  # noqa: BLE001
            pass


def cache_invalidate(db, user_id: str) -> None:
    """Drop a user's cached rankings (commit/skip/chat intent/profile
    changes). Best-effort, like every cache operation."""
    from . import store
    try:
        db.query(store.RankingCache).filter_by(user_id=user_id).delete()
        db.commit()
    except Exception:  # noqa: BLE001
        try:
            db.rollback()
        except Exception:  # noqa: BLE001
            pass
