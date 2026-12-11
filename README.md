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
2. Mess parity — today's mess at ₹0 always competes, often wins.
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
| `POST /api/benchmark/run?live=true` | 40-case benchmark |

Every decision response carries `recommendation`, `alternatives`,
`blocked` (each with a why), `budget`, `trace` and the six `moments`
flags. API docs: `/docs`.

## LLM boundary

The engine decides; the model explains. `GEMINI_API_KEY` enables
narration polish and the live benchmark baselines. Without it, templates
answer and the baselines report pending. The engine never waits on the
model and the model never invents a shop, price, or budget number.

## Data

`app/seed_data.py` holds the eatery catalog, mess timetable, weekday
habits and demo scenarios. **All names/prices are seeded demo
placeholders, not verified real data.** Real CUSAT eateries swap in by
editing that file only.

## Deploy (Vercel)

Repo: `kishannothingbackup/messmind`. Vercel project deploys from
`main` via git source; `vercel.json` routes everything to
`api/index.py`. Set `DATABASE_URL` (Neon Postgres) in project env vars —
serverless functions cannot keep a SQLite file. `GEMINI_API_KEY` is
optional.

## Known limits (honest)

- Single demo user (`demo`) — no multi-user auth yet.
- Habits are seeded; LLM inference from real history is stubbed.
- Benchmark engine number is a spec check, not a measured result.
- Shop data is placeholder until verified on the ground.
