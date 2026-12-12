"""MessMind LLM layer — ranking, chat reading, narration, memory.

Architecture: deterministic guardrails around the model. The engine
decides what is allowed (budget, vetoes, cooldown, group cap, hours,
class feasibility) and emits a candidate set; rank_candidates() asks
the model to order only those candidates for taste, variety and
mood, and the server validates every returned dish_id against the
set before applying it. Hard limits are never computed here and the
model can never introduce a shop, dish or price. With no
GEMINI_API_KEY set — or on any model failure — the deterministic
fallback ranking stands, labelled as fallback, and templates answer
narration. The app must work with the LLM down.
"""
from __future__ import annotations

import os

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")
GEMINI_MODEL = "gemini-3.5-flash-lite"  # 11 Dec 2026: 2.0-flash retired (404) and 2.5-flash retired for new users (404); 3.8-flash exists but is overloaded (503/timeouts). 3.5-flash-lite verified live via /api/health?probe=1: ok in 0.5s.


def narrate_learning(shop_name: str, reason: str | None) -> str:
    """What the app says after a skip-why. Template first, LLM if available."""
    reason_map = {
        "too_far": f"Got it — {shop_name} is too far for you before 2pm classes. "
                   "I'll stop suggesting it when time is tight.",
        "too_costly": f"Got it — {shop_name} is too costly for your week. "
                      "I'll keep it out until your budget loosens up.",
        "didnt_like": f"Got it — you didn't like {shop_name}. "
                      "I'll stop pushing it and learn what you do like.",
        "friends_no": f"Got it — your friends didn't want {shop_name}. "
                      "I'll weigh the group harder next time.",
    }
    text = reason_map.get(reason or "",
                          f"Got it — noted about {shop_name}. I'll adjust what I suggest.")
    return _maybe_polish(text)


def explain_decision(decision: dict) -> str:
    """One or two plain sentences from the engine's trace."""
    rec = decision.get("recommendation")
    budget = decision.get("budget", {})
    if not rec:
        text = "Nothing fits every rule right now — every option is blocked, and the trace says why."
        return _maybe_polish(text)
    if decision.get("ranking_source") == "ai" and rec.get("ai_reason"):
        text = (f"{rec['shop_name']} — {rec['dish']} at "
                f"Rs.{rec['landed_cost']} a head. {rec['ai_reason']}")
        return _maybe_polish(text)
    if rec["type"] == "mess":
        saving = ""
        cheapest = min((c["landed_cost"] for c in decision.get("alternatives", [])),
                       default=None)
        if cheapest:
            saving = f" It saves you Rs.{cheapest} a head over eating out."
        text = (f"Mess wins today — {rec['dish']} for Rs.0.{saving} "
                f"You have Rs.{budget.get('money_left')} left for "
                f"{budget.get('days_left')} days.")
    else:
        reasons = "; ".join(rec.get("reasons", [])[:2])
        text = (f"{rec['shop_name']} — {rec['dish']} at Rs.{rec['landed_cost']} a head "
                f"({reasons}). Safe today is Rs.{budget.get('safe_today')}.")
    return _maybe_polish(text)


def _maybe_polish(text: str) -> str:
    """If a key exists, let the model rephrase in one warm sentence.
    Any failure, timeout or empty reply returns the template unchanged."""
    if not GEMINI_API_KEY:
        return text
    try:
        import httpx
        resp = httpx.post(
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{GEMINI_MODEL}:generateContent?key={GEMINI_API_KEY}",
            json={"contents": [{"parts": [{"text": (
                "Rephrase this app message in one warm, plain sentence, "
                "keeping every number and fact exactly as written. "
                "Do not add new facts, shops, prices or claims.\n\n" + text)}]}]},
            timeout=5.0)
        data = resp.json()
        out = data["candidates"][0]["content"]["parts"][0]["text"].strip()
        return out or text
    except Exception:
        return text


def rank_candidates(context: dict, candidates: list) -> dict | None:
    """Ask Gemini to rank guardrail-approved candidates.

    `candidates` are prompt-shaped dicts (app/ranking.candidate_for_
    prompt); `context` is ranking.build_ranking_context output.
    Returns the model's raw parsed JSON {"ranked": [{"dish_id",
    "reason"}], "mess_note": ...} or None when unavailable. The
    caller MUST validate with ranking.validate_ranking — this
    function trusts nothing and repairs nothing."""
    if not GEMINI_API_KEY or not candidates:
        return None
    import json as _json
    prompt = (
        "You are MessMind, a campus eating steward for a hostel student "
        "in Kerala. Deterministic guardrails have already approved every "
        "candidate below: each fits the budget cap, diet vetoes, heavy-"
        "food cooldown, group limits, opening hours and class timing. "
        "Your job is the judgement rules cannot do: rank them for this "
        "student, this meal, today.\n\n"
        "Reason about: taste and how satisfying the dish sounds; variety "
        "and repetition against recent_history (do not crown the same "
        "dish or shop day after day); whether today calls for a treat "
        "(healthy pool, rollover saved, Friday/weekend mood) or for "
        "saving (tight pool, shortfall — then mess or the cheapest good "
        "option should win); the mess dish today (a special mess meal "
        "can genuinely be the best pick; plain mess repeated for days "
        "is a reason to go out); learned_patterns and memory_report; "
        "walk time and class tightness; squad context. The cheapest "
        "option is not automatically the best when the pool is healthy. "
        "Mess is a real option, not a default.\n\n"
        f"CONTEXT (JSON): {_json.dumps(context)}\n\n"
        f"CANDIDATES (JSON): {_json.dumps(candidates)}\n\n"
        "Rank the hero plus up to 7 alternatives. Use ONLY dish_id "
        "values from CANDIDATES, each at most once. Never invent a "
        "dish, shop, price or fact; reasons may quote only costs and "
        "facts given above. Each reason: one short plain sentence a "
        "student would find convincing, no hype. mess_note: one short "
        "sentence on why mess is or is not the pick today.\n"
        "Reply with ONLY a JSON object, no other text: "
        '{"ranked": [{"dish_id": "...", "reason": "..."}], '
        '"mess_note": "..."}'
    )
    try:
        import httpx
        resp = httpx.post(
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{GEMINI_MODEL}:generateContent?key={GEMINI_API_KEY}",
            json={"contents": [{"parts": [{"text": prompt}]}]},
            timeout=15.0)
        data = resp.json()
        text = data["candidates"][0]["content"]["parts"][0]["text"].strip()
        if text.startswith("```"):
            text = text.strip("`").strip()
            if text.lower().startswith("json"):
                text = text[4:].strip()
        parsed = _json.loads(text)
        return parsed if isinstance(parsed, dict) else None
    except Exception:
        return None


CHAT_INTENTS = ("cheaper", "different", "skip", "set_allowance", "veg",
                "faster", "explain", "budget", "greeting", "set_mess_menu",
                "other")


def understand_chat(message: str, context: dict,
                    history: list | None = None) -> dict | None:
    """Ask Gemini what the user wants in a chat message.

    Returns {"intent": ..., "slots": {...}, "reply": ...} or None when the
    model is unavailable (no key, timeout, bad JSON). The caller must
    treat None as "AI unavailable" — never answer with a canned reply
    and pretend the model said it. The model only classifies and drafts;
    the server executes every action deterministically from the engine's
    own numbers, so a reply can never invent a shop, a price or a pick.
    """
    if not GEMINI_API_KEY:
        return None
    import json as _json
    hist = "\n".join(f"{h.get('role', 'user')}: {h.get('text', '')}"
                     for h in (history or [])[-4:])
    prompt = (
        "You are MessMind, a campus eating steward. Answer in 1-3 short plain sentences. "
        "Use ONLY the numbers, shops, dishes and prices in the context below. Never invent "
        "a shop, dish, price or fact. If the user asks for something you cannot do from this "
        "context, say so plainly.\n\n"
        f"CONTEXT (JSON): {_json.dumps(context)}\n\n"
        f"RECENT CHAT:\n{hist or '(none)'}\n\n"
        f"USER: {message}\n\n"
        "Reply with ONLY a JSON object, no other text: "
        '{"intent": one of cheaper|different|skip|set_allowance|veg|faster|explain|budget|greeting|set_mess_menu|other, '
        '"slots": {"amount": number or null, "dish": string or null, '
        '"day": string or null, "meal": string or null}, '
        '"reply": "your 1-3 sentence reply"}. '
        "Intent guide: cheaper = wants a lower-priced option; different = wants another option "
        "without rejecting this one; skip = explicitly rejects the current pick (does not want it, "
        "not feeling it, hates it); set_allowance = wants to change the money left or weekly "
        "allowance (put the rupee number in slots.amount, resolving it from the recent chat if "
        "the message only says 'update it'); veg = vegetarian only; faster = quickest or nearest; "
        "explain = why this pick; budget = how the money stands; greeting = hello; "
        "set_mess_menu = user states what their hostel mess serves on a day/meal (e.g. 'Monday "
        "dinner in mess is egg curry and chapati', 'change Friday lunch to biryani') — put the "
        "weekday name (or 'today'/'tomorrow') in slots.day, breakfast/lunch/dinner in slots.meal, "
        "and the dish text exactly as the user said it in slots.dish, never inventing a dish; "
        "other = anything else."
    )
    try:
        import httpx
        resp = httpx.post(
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{GEMINI_MODEL}:generateContent?key={GEMINI_API_KEY}",
            json={"contents": [{"parts": [{"text": prompt}]}]},
            timeout=20.0)
        data = resp.json()
        text = data["candidates"][0]["content"]["parts"][0]["text"].strip()
        if text.startswith("```"):  # tolerate a fenced code block
            text = text.strip("`").strip()
            if text.lower().startswith("json"):
                text = text[4:].strip()
        parsed = _json.loads(text)
        intent = str(parsed.get("intent", "other"))
        if intent not in CHAT_INTENTS:
            intent = "other"
        reply = str(parsed.get("reply", "")).strip()
        if not reply:
            return None
        return {"intent": intent, "slots": parsed.get("slots") or {},
                "reply": reply}
    except Exception:
        return None


def probe_llm(model: str | None = None) -> dict:
    """One minimal Gemini call, reporting only the outcome category.

    Returns {"status": "ok"} on success, otherwise {"status": "http_400" |
    "http_403" | "http_404" | "exception", "error": <Google's message>}.
    Google's error text never contains the key, so it is safe to surface.
    Used by /api/health?probe=1 to tell a bad key from a disabled API
    from a wrong model name, without ever revealing the key. `model`
    overrides GEMINI_MODEL for one call, to test candidates without a
    redeploy. Timeout 55s: the first probe of 3.8-flash hit the 20s cap
    with a ReadTimeout, so a short timeout cannot tell slow from broken.
    """
    if not GEMINI_API_KEY:
        return {"status": "no_key"}
    use_model = model or GEMINI_MODEL
    try:
        import httpx
        import time
        t0 = time.monotonic()
        resp = httpx.post(
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{use_model}:generateContent?key={GEMINI_API_KEY}",
            json={"contents": [{"parts": [{"text": "Say hi in one word."}]}]},
            timeout=55.0)
        took = round(time.monotonic() - t0, 1)
        data = resp.json()
        if resp.status_code == 200 and "candidates" in data:
            return {"status": "ok", "model": use_model, "seconds": took}
        err = data.get("error", {}) if isinstance(data, dict) else {}
        return {"status": f"http_{resp.status_code}", "model": use_model,
                "seconds": took, "error": str(err.get("message", data))[:200]}
    except Exception as exc:  # noqa: BLE001 - surfaced in health only
        return {"status": "exception", "model": use_model,
                "error": type(exc).__name__}


def write_memory_report(patterns: list, recent_events: list) -> str | None:
    """3-5 sentence memory summary, written ONLY from the deterministic
    mined patterns and a compact recent-events summary.

    Returns None on any failure (no key, timeout, bad response) — the
    caller keeps the previous report. This text is context for chat,
    never a source of decisions, and it must not invent facts: every
    claim has to come from the pattern notes / event lines passed in.
    """
    if not GEMINI_API_KEY:
        return None
    if not patterns and not recent_events:
        return None
    import json as _json
    prompt = (
        "You write a short memory note about one hostel student's eating "
        "habits for an app that recommends meals. Write 3-5 plain "
        "sentences in second person ('You usually...'). Use ONLY the "
        "facts in the mined patterns and recent events below. Never "
        "invent a shop, dish, price, day, reason or habit that is not "
        "stated there. If the evidence is thin, say the picture is "
        "still forming. Do not give advice.\n\n"
        f"MINED PATTERNS (JSON): {_json.dumps(patterns)}\n\n"
        f"RECENT EVENTS (oldest first):\n" + "\n".join(recent_events)
    )
    try:
        import httpx
        resp = httpx.post(
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{GEMINI_MODEL}:generateContent?key={GEMINI_API_KEY}",
            json={"contents": [{"parts": [{"text": prompt}]}]},
            timeout=20.0)
        data = resp.json()
        text = data["candidates"][0]["content"]["parts"][0]["text"].strip()
        return text or None
    except Exception:
        return None


def infer_habits(meal_events: list) -> dict:
    """Weekday dinner-out pattern, from real meal history.

    v1: the seeded habits stand until enough history exists; the LLM
    inference is wired to run only when a key is set and 14+ events
    exist. Until then this returns None and the caller keeps seeds.
    """
    if not GEMINI_API_KEY or len(meal_events) < 14:
        return None
    return None  # inference prompt lives here once history is real
