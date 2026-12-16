# Penwell tests

These tests only read the app; they never change it. They need a PostgreSQL server
they can create throwaway databases on.

## Functional suite (pytest)

```bash
pip install -r tests/requirements-test.txt
# optional, defaults to postgresql+psycopg://penwell:penwell@localhost:5432/penwell_pytest
export TEST_DATABASE_URL=postgresql+psycopg://user:pass@localhost:5432/penwell_pytest
pytest tests -v
```

| File | What it checks |
|------|----------------|
| `test_unit_math.py` | Reading time and snippet helpers as math properties (Hypothesis), password hashing, JWT |
| `test_api_users.py` | Registration rules, login, `/user/me`, `/user/posts/{id}` |
| `test_api_posts.py` | Post create/read/update/delete, drafts, ownership, validation boundaries |
| `test_api_pagination_likes.py` | Pages partition the published set; likes counter equals like rows; toggle parity |
| `test_security.py` | Forged/expired tokens, CORS, login timing side channel (Mann-Whitney U), rate limiting |
| `test_concurrency.py` | Race conditions against a real 2-worker uvicorn server |
| `test_contract_and_migrations.py` | README and frontend vs backend routes; `alembic upgrade head` on an empty DB |

Every table is emptied before each test. The concurrency tests start their own
server and write its log to `PENWELL_SERVER_LOG` (default `/tmp/penwell-live-server.log`).

## Frontend tests (Node 18+)

```bash
node --test tests/frontend/app.test.mjs
```

Loads `frontend/app.js` in a sandbox and checks HTML escaping, token parsing, the
sign-in redirect guard and that every `innerHTML` gets escaped markup.

## Load tests

`tests/perf/loadgen` is a Go load generator that records every request
(closed loop with C workers, or open loop with Poisson arrivals).
`tests/perf/bench.py` seeds a benchmark database, starts the server, runs the
scenarios and works out percentiles, confidence intervals and the scalability fit.

```bash
python tests/perf/bench.py --out results/            # everything, about an hour
python tests/perf/bench.py --out results/ --resume --sections sweep,stall   # just some sections
```

Sections: `endpoints`, `mixed`, `sweep`, `open`, `hol`, `timing`, `stall`, `size`.
Each starts on a fresh server, and a server that has not answered `/health` within
20 s of a run is restarted, so one freeze cannot spill into the next measurement.
Results go to `results/summary.json`, with every request in `results/raw/`.
