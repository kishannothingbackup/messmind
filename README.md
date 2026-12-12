# MessMind — backend

Weekly campus eating steward for CUSAT students. Hack For Tomorrow 2026,
Govt. Model Engineering College, Kochi. Theme: Cognition.

One line: **11 rules in the engine, 1 question on screen, 6 visible
thinking moments.** The week is the unit, the group is the user, and the
hostel mess at ₹0 is the baseline every decision is measured against.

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

## The engine rules

1. Meal routing by clock (breakfast / lunch / dinner); closed shops excluded.
2. Mess parity — today's mess at ₹0 always competes as a strong but
   beatable baseline (score 65 + special-dish/after-out bonuses vs
   outside scored on price-vs-cap, walk and variety): mess wins tight
   weeks and good mess days, a healthy pool headlines outside with
   mess as the ₹0 fallback.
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
| `POST /api/reset` | Fresh week, default squad |
| `POST /api/commit` | Tap-to-commit: provisionally deduct a dish |
| `POST /api/check-in` | Lazy confirm: `confirmed` / `ate_mess` / `adjusted` |
| `POST /api/skip` | Skip a shop; 2nd skip asks why once |
| `GET /api/week` | Budget, history, pending commits, habits |
| `POST /api/onboarding` | 3-question cold start |
| `GET/POST /api/squad` · `POST /api/squad/blind` | Presets + blind session |
| `POST /api/ping` | Crowd availability ping |
| `POST /api/auth/register` · `/api/auth/login` | Email + password accounts; returns a bearer token |
| `GET /api/auth/me` · `POST /api/auth/logout` | Who is signed in; revoke the token |
| `POST /api/benchmark/run?live=true` | 40-case benchmark |

Accounts are real: passwords are PBKDF2-hashed, tokens are opaque
random strings stored only as hashes, each account gets its own week,
squad and history. No token → the shared `demo` user (what the demo
page and a first-time judge see); a bad token → 401, never silently
demo. The demo page has a small login box; the token lives in the
browser's local storage.

Every decision response carries `recommendation`, `alternatives`,
`blocked` (each with a why), `budget`, `trace` and the six `moments`
flags. API docs: `/docs`.

## LLM boundary

The engine decides; the model explains. `GEMINI_API_KEY` enables
narration polish and the live benchmark baselines. Without it, templates
answer and the baselines report pending. The engine never waits on the
model and the model never invents a shop, price, or budget number.

## Data — provenance (11 Dec 2026)

`app/seed_data.py` holds the eatery catalog, mess timetable, weekday
habits and demo scenarios. The catalog is now **real CUSAT eateries**
researched from public listings (Skip Menu, Justdial, Magicpin, Zomato,
al-taza.com) — see the per-shop comments in the file for the source of
every price. Three honesty tiers:

- **Verified** — the outlet's own menu or a consistent aggregator
  listing (Al Taza, Kismath, Hotel Sree Aryaas, Pallath).
- **Approximate** — chain menu from another outlet, or review-reported
  (Thaal Kitchen, Dindigul Thalappakatti, Biriyani Souq's ~₹100 biriyani).
- **Estimate** — no current public price found; conservative figure
  inside the listing's range (CUSAT Restaurant only — verify on foot).

The **mess timetable** is the real Sagar mess menu (photo, 12 Dec
2026; serving times in `seed_data.py`). Still not real: seven shops
found but unpriced (CAFE CUSAT, Pathirakozhi, Grill B, Navya Bake Shop,
Al Fouz Bakery, Le Hayat, Falafil Dubai). No juice-corner entry exists:
no standalone juice shop with a public menu was found near campus.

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
- Mess timetable is the real Sagar menu (12 Dec 2026 photo);
  CUSAT Restaurant prices are estimates until checked on foot.
- Thaal Kitchen / Thalappakatti prices are chain prices, not this
  outlet's own list; Biriyani Souq's ₹100 is review-reported.
