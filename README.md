# MessMind — backend

Weekly campus eating steward for CUSAT students. Hack For Tomorrow 2026,
Govt. Model Engineering College, Kochi. Theme: Cognition.

One line: **deterministic guardrails around an AI ranker, 1 question
on screen, 6 visible thinking moments.** The engine owns everything
that must never be wrong — budget maths, vetoes, cooldown, group cap,
opening hours, class feasibility — and emits the candidate set of
dishes allowed right now. The LLM then ranks only those candidates
for taste, variety, repetition and treat-worthiness; the server
validates every returned dish_id against the set, and if the model
is down or invents an id, a deterministic fallback ranking stands,
labelled as fallback. The week is the unit, the group is the user,
and the hostel mess at ₹0 is the baseline every decision is measured
against.

## Run locally

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload          # API on http://127.0.0.1:8000
```

No `DATABASE_URL` set → SQLite file `messmind.db` in the project root.
Set `DATABASE_URL` to a Postgres URL (Neon) for production.

## Commands

```bash
pytest                                  # engine + API smoke tests
python -m app.benchmark                 # 40-case benchmark (spec check;
                                        # LLM baselines pending without a key)
```

## The guardrail rules

1. Meal routing by clock (breakfast / lunch / dinner); closed shops excluded.
   Outside a window the decision is for the next meal, and after dinner
   closes (22:00 IST) that is **tomorrow's breakfast**: mess menu, learned
   patterns, shop hours, week maths and the ranking cache all key off the
   meal's date (`meal_date` / `meal_weekday` / `meal_at` in the payload),
   never the request clock. Saturday 22:51 decides Sunday breakfast with
   Sunday's `days_left`; Sunday night rolls into the fresh Monday week.
2. Mess parity — today's mess at ₹0 is always in the candidate set
   as a strong but beatable baseline, and always present in the
   alternatives when it is not the hero.
3. Weekly burn — safe today = money left ÷ days left.
4. Later-meal reserve — hold back money for a usual dinner-out tonight.
5. Rest-of-week check — planned outs vs money left.
6. Heavy-meal cooldown — 2 heavy meals in 4 days blocks heavy dishes.
7. Class-break cutoff — soft ("Tight: N mins to spare"), override is a signal.
8. Group intersection — tightest cap wins; live cap or dated tag.
9. Skip learning — 2 skips → 7-day mute + "Why?"; 3rd skip → hide.
10. Queue staleness — no ping in 45 min → "unverified", never shown as open.
11. Budget confidence — confirmed vs unconfirmed spend shown as such.

Money maths: `money_left = allowance − confirmed − unconfirmed`;
`safe_today = money_left // days_left`;
`meal_cap = max(0, safe_today − later_meal_reserve)`;
`landed_cost = dish price + auto fare` (auto only when walking takes >12 min).

## API (all under `/api`)

| Call | What it does |
|---|---|
| `GET /api/today?scenario=monday\|thursday\|rush` | The decision + trace for now (or a demo state) |
| `POST /api/decide` | Same, with `{scenario, at}` body |
| `GET /api/scenarios` | The three simulator states |
| `POST /api/seed/{scenario}` | Load a demo state into the live store |
| `POST /api/reset` | Fresh week (demo: restores the judge account) |
| `POST /api/commit` | Tap-to-commit: provisionally deduct a dish |
| `POST /api/check-in` | Lazy confirm: `confirmed` / `ate_mess` / `adjusted` |
| `POST /api/skip` | Skip a shop; 2nd skip asks why once |
| `GET /api/week` | Budget, history, pending commits, habits |
| `POST /api/onboarding` | 3-question cold start |
| `GET/POST /api/squad` · `POST /api/squad/blind` | Presets + blind session |
| `POST /api/ping` | Crowd availability ping |
| `POST /api/auth/register` · `/api/auth/login` | Email + password accounts; returns a bearer token |
| `GET /api/auth/me` · `POST /api/auth/logout` | Who is signed in; revoke the token |
| `POST /api/benchmark/run?live=true` | 40-case benchmark (deterministic fallback ranking; LLM baselines live) |

Accounts are real: passwords are PBKDF2-hashed, tokens are opaque
random strings stored only as hashes, each account gets its own week,
squad and history. A bad token → 401, never silently demo. The demo
page has a small login box; the token lives in the browser's local
storage.

No token → the shared **judge demo account** ("Judge Demo",
@judge): five past weeks of seeded, patterned history plus a
lived-in current week, generated relative to today so it never goes
stale — Wednesday-lunch speed preference, Friday Al Taza shawarma
habit, Tuesday mess avoidance, Monday mess biriyani, Saturday
sadhya, current-week spend with one pending check-in, two labelled
demo-friend squad presets, mined learned patterns and a memory
report composed deterministically from those patterns (labelled as
seeded history). It seeds once on first demo access (converting any
older demo test state), judge interactions then persist, and
`POST /api/reset` on demo restores the judge state. Loading a
scenario (`POST /api/seed/{scenario}`) replaces it until reset.
Real registered users are never seeded.

Every decision response carries `recommendation`, `alternatives`
(max 2 per shop; mess always present when it is not the hero),
`blocked` (each with a why), `budget`, `trace`, the six `moments`
flags, and ranking provenance: `ranking_source` (`"ai"` or
`"fallback"`), `ai_reasons` (dish_id → one-line reason, only when the
model actually ranked) and `mess_note`. API docs: `/docs`.

## LLM boundary — model inside, checks around it

Guardrails first: the engine filters the catalog by cap, vetoes,
cooldown, group intersection, opening hours, class feasibility and
skip mutes, producing the candidate set. The ranker sees a prefiltered
slice (top ~14 by fallback score, max 3 per shop, always including
mess, the cheapest outside option and one treat option) plus context — weekday/meal,
today's mess dish, pool state, last ~10 meals, learned patterns and
memory report, preferences, squad — and returns ranked dish_ids with
one-line reasons. The server validates: a hallucinated hero discards
the ranking, hallucinated alternatives and duplicates are dropped,
prices always come from the catalog, and a reason quoting a wrong
rupee amount is dropped. Validated rankings are cached in the DB
(30-min TTL, keyed by user/date/meal/candidate-set/history/context;
invalidated on commit, skip, check-in and chat intent) so reloads do
not re-call the model; fallbacks are never cached. Scenario decisions
and the 40-case benchmark always use the deterministic fallback
ranking, so their numbers are reproducible; the fallback score
saturates price points below half the cap and penalises repeating
yesterday's dish, so it does not crown the cheapest combo daily.
`GEMINI_API_KEY` enables the ranker, chat, narration polish and the
live benchmark baselines. Without it, the labelled fallback ranks and
templates answer. The model never invents a shop, dish, price or
budget number that can reach the screen.

## Data — provenance (12 Dec 2026)

`app/seed_data.py` holds the eatery catalog, mess timetable, weekday
habits and demo scenarios. Every live-catalog price was read from the
outlet's own **Google Maps menu section or menu-card photo** on
12 Dec 2026 (research notes:
`~/workspace/cusat-restaurants-gmaps-2026-12-12.md`); per-shop
comments in the file give the source and photo date. Combo dishes
(bread + curry) are priced as the sum of verified components.
Catalog: CUSAT Restaurant, CAFE CUSAT (menu photo Mar 2025 — oldest
source), Biriyani Souq, Kismath, Falafil Dubai (breakfast only),
Le Hayat, Al Taza, Pallath, Dindigul Thalappakatti. Excluded, not
guessed: Hotel Sree Aryaas and Grill B (permanently closed on Maps),
Thaal Kitchen (menu prices not reliably transcribed), Pathirakozhi
(~2.5 km, too far to walk), Navya Bake Shop (snacks only), Al Fouz
Bakery (no readable prices).

The **mess timetable** is the real Sagar mess menu (photo, 12 Dec
2026; serving times in `seed_data.py`). No juice-corner entry exists:
no standalone juice shop with a public menu was found near campus.

## Real data in the database — catalog/menu sync

`seed_data.py` is the verified source (provenance above), but it is
not what live requests read. On every cold start, `store.session()`
runs `sync_catalog()`, which upserts the 9 shops, their menu items
and the 21 Sagar mess-default cells into DB tables
(`catalog_shops`, `catalog_items`, `mess_menu_defaults`, plus a
`catalog_sync_meta` singleton) in Neon/SQLite. Live snapshots —
engine guardrails, LLM ranker candidates, chat context, commits,
skip narration, judge-demo seeding, profile mess menu — all read
those DB rows at request time, so the real AI works on database
data. Catalog reads are bulk-loaded (3 queries: shops, items, mess
cells) and cached in-process for 60s
(`MESSMIND_CATALOG_CACHE_TTL`, 0 disables): warm requests do zero
catalog queries, and a direct DB price edit appears within the TTL
(or immediately after a sync, which always reads fresh and repairs).
This cache exists because per-event catalog reloads once made
`/api/today` take 41s over Vercel→Neon latency; query-count
regression tests live in `tests/test_performance.py`. Postgres
connections are pooled per warm instance (pre-ping + recycle) for
the same reason.

Sync rules: hash-gated (active DB rows hashing to the seed hash =
no writes, cheap cold start); stale prices/names/tags/hours/walk
times are overwritten with verified values; shops/items dropped
from the seed (e.g. permanently closed Sree Aryaas) are
**deactivated, not deleted** — history references shop ids and
enrichment still resolves their names, but inactive rows never
reach a decision. User data, history and custom mess menus are
never touched; new users and the judge demo get the Sagar default
from `mess_menu_defaults`, overlaid by any menu the user saved.

Verify prod without DB access: `GET /api/health?catalog=1` returns
shop/item/mess counts, the DB catalog version hash, `matches_seed`,
inactive-shop count, shop ids and the last sync result.

Fixed demo scenarios and the benchmark still read seed constants
directly — deliberately, so their published deterministic numbers
never move with DB state. They are simulators, not live AI paths.

## Deploy (Vercel)

Repo: `kishannothingbackup/messmind`. Vercel project deploys from
`main` via git source; `vercel.json` routes everything to
`api/index.py`. Set `DATABASE_URL` (Neon Postgres) in project env vars —
serverless functions cannot keep a SQLite file. `GEMINI_API_KEY` is
optional.

## Live benchmark results (11 Dec 2026, measured on the deployed API)

`POST /api/benchmark/run?live=true`, 40 cases, model
`gemini-3.5-flash-lite` (2.0-flash and 2.5-flash are retired; 3.8-flash
is overloaded — see `app/llm.py`). Three live runs, same story:

| Baseline | Failures / 40 |
|---|---|
| MessMind engine | **0** (all three runs) |
| Plain chatbot, one sentence | 8, 8, **10** |
| Same LLM, given everything MessMind knows | 2, 6, **6** |

Bold = latest run. Failures count only answers the grader could check:
about 26 of 80 LLM calls per run hit the free-tier rate limit and came
back empty (ungraded), so the failure counts are a floor, not a
ceiling. The plain chatbot also invents eateries that do not exist
(Ceylon Bake House, Ammachi Hotel, Pai Brothers Fast Food) — the
engine only ever recommends real shops from the catalog.

## Known limits (honest)

- Habits are seeded; LLM inference from real history is stubbed.
- Mess timetable is the real Sagar menu (12 Dec 2026 photo).
- Catalog prices are Google Maps menu prices (12 Dec 2026); CAFE
  CUSAT's menu photo is from Mar 2025, the oldest source.
