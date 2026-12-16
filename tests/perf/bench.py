"""Penwell load and latency benchmark.

Seeds a throwaway database, starts Penwell under uvicorn, drives it with the Go
load generator (tests/perf/loadgen) and works out the statistics:

  * percentiles p1 ... p99.9 with 95% bootstrap confidence intervals
  * throughput, error rate with a Wilson 95% interval, Apdex (T = 100 ms)
  * Little's Law check  L = X * W  (closed loop: L should equal the worker count)
  * Universal Scalability Law fit  X(N) = lN / (1 + s(N-1) + kN(N-1))
  * open-loop Poisson arrivals compared with an M/G/c queueing model
  * head-of-line blocking: /health latency while slow logins run
  * login timing side channel (Mann-Whitney U, Cliff's delta)
  * feed latency vs. number of posts (least-squares fit)

Usage:
  python tests/perf/bench.py --out results/ [--quick]
Needs: PostgreSQL, Go (to build the load generator), and the packages in tests/requirements-test.txt.
"""
import argparse
import csv
import json
import math
import os
import platform
import shutil
import socket
import statistics
import subprocess
import sys
import time
import uuid
from pathlib import Path

import numpy as np
from scipy import optimize, stats

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

DB_URL = os.environ.get("BENCH_DATABASE_URL", "postgresql+psycopg://penwell:penwell@localhost:5432/penwell_bench")
os.environ["DATABASE_URL"] = DB_URL
os.environ.setdefault("SECRET_KEY", "bench-secret-key-not-for-production-0123456789")
os.environ.setdefault("CORS_ORIGINS", "http://localhost:5500")

from sqlalchemy import create_engine, text  # noqa: E402
from sqlalchemy.engine import make_url  # noqa: E402

PCTS = [1, 5, 10, 25, 50, 75, 90, 95, 99, 99.9]
APDEX_T = 100.0  # ms
PASSWORD = "bench-password-1"


# ---------------------------------------------------------------- database

def reset_db():
    url = make_url(DB_URL)
    admin = create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        c.execute(text(f'DROP DATABASE IF EXISTS "{url.database}" WITH (FORCE)'))
        c.execute(text(f'CREATE DATABASE "{url.database}"'))
    admin.dispose()
    from backend.database import Base
    from backend import model  # noqa: F401
    eng = create_engine(DB_URL)
    Base.metadata.create_all(eng)
    return eng


def seed(eng, n_users, n_posts, like_prob=0.02):
    from backend.utils import hash_password
    h = hash_password(PASSWORD)
    with eng.begin() as c:
        c.execute(text("TRUNCATE likes, post_table, user_table CASCADE"))
        c.execute(text("""
            INSERT INTO user_table (id, username, email, password)
            SELECT gen_random_uuid(), 'bench_user_' || i, 'bench' || i || '@bench.dev', :h
            FROM generate_series(1, :n) i"""), {"h": h, "n": n_users})
        c.execute(text("""
            WITH u AS (SELECT id, row_number() OVER (ORDER BY username) - 1 AS rn FROM user_table)
            INSERT INTO post_table (id, title, content, published, likes, user_id, created_at)
            SELECT gen_random_uuid(), 'Bench post number ' || i,
                   repeat('lorem ipsum dolor sit amet ', 40 + (i * 37) % 260),
                   (i % 5) <> 0, 0, u.id, now() - (i || ' minutes')::interval
            FROM generate_series(1, :n) i JOIN u ON u.rn = i % :nu"""), {"n": n_posts, "nu": n_users})
        c.execute(text("""
            INSERT INTO likes (post_id, user_id)
            SELECT p.id, u.id FROM post_table p CROSS JOIN user_table u
            WHERE p.published AND random() < :p"""), {"p": like_prob})
        c.execute(text("""
            UPDATE post_table p SET likes = l.n
            FROM (SELECT post_id, count(*) n FROM likes GROUP BY post_id) l WHERE l.post_id = p.id"""))
    with eng.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
        c.execute(text("VACUUM ANALYZE"))
    with eng.connect() as c:
        return {k: c.execute(text(q)).scalar() for k, q in {
            "users": "SELECT count(*) FROM user_table",
            "posts": "SELECT count(*) FROM post_table",
            "published": "SELECT count(*) FROM post_table WHERE published",
            "likes": "SELECT count(*) FROM likes"}.items()}


def scenario_file(eng, path, n_users=100):
    from backend.oauth import create_access_token
    with eng.connect() as c:
        posts = [str(r[0]) for r in c.execute(text("SELECT id FROM post_table WHERE published"))]
        users = c.execute(text("SELECT id, username FROM user_table ORDER BY username LIMIT :n"), {"n": n_users}).all()
        own = {}
        for pid, uid in c.execute(text("SELECT id, user_id FROM post_table")):
            own.setdefault(str(uid), []).append(str(pid))
    reqs = [
        dict(name="health", method="GET", path="/health"),
        dict(name="feed", method="GET", path="/?limit=10&offset={offset}"),
        dict(name="feed_signed_in", method="GET", path="/?limit=10&offset={offset}", auth=True),
        dict(name="posts_most_liked", method="GET", path="/posts?sort=most_liked&limit=10&offset={offset}"),
        dict(name="posts_newest", method="GET", path="/posts?sort=newest&limit=10&offset={offset}"),
        dict(name="post_read", method="GET", path="/posts/{post}"),
        dict(name="post_read_signed_in", method="GET", path="/posts/{post}", auth=True),
        dict(name="user_me", method="GET", path="/user/me", auth=True),
        dict(name="user_posts", method="GET", path="/user/posts/{user_id}", auth=True),
        dict(name="create_post", method="POST", path="/posts", auth=True,
             body='{"title":"Load test post {uniq}","content":"' + "words of content " * 60 + '","published":false}'),
        dict(name="edit_post", method="PATCH", path="/posts/{own_post}", auth=True, body='{"title":"Edited title {uniq}"}'),
        dict(name="like_toggle", method="POST", path="/post/{post}/like", auth=True),
        dict(name="login", method="POST", path="/login", body='{"identifier":"{username}","password":"' + PASSWORD + '"}'),
        dict(name="register", method="POST", path="/new_user",
             body='{"username":"lt_{uniq}","email":"lt_{uniq}@bench.dev","password":"' + PASSWORD + '"}'),
    ]
    sc = {
        "requests": reqs,
        "posts": posts,
        "users": [{"id": str(u), "username": n, "token": create_access_token({"sub": str(u)}),
                   "own_posts": own.get(str(u), [])} for u, n in users],
    }
    Path(path).write_text(json.dumps(sc))
    return sc


def mixed_scenario(sc, path):
    weights = {"feed": 35, "feed_signed_in": 10, "post_read": 25, "post_read_signed_in": 5, "posts_most_liked": 8,
               "user_me": 5, "like_toggle": 6, "create_post": 2, "edit_post": 2, "login": 2}
    mix = dict(sc)
    mix["requests"] = [dict(r, weight=weights[r["name"]]) for r in sc["requests"] if r["name"] in weights]
    Path(path).write_text(json.dumps(mix))


# ---------------------------------------------------------------- server and load generator

def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


class Server:
    def __init__(self, workers, log_path):
        self.port = free_port()
        self.base = f"http://127.0.0.1:{self.port}"
        self.log = open(log_path, "a")
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "backend.main:app", "--host", "127.0.0.1", "--port", str(self.port),
             "--workers", str(workers), "--log-level", "warning", "--no-access-log"],
            cwd=ROOT, env=dict(os.environ), stdout=self.log, stderr=subprocess.STDOUT,
            start_new_session=True)   # own process group, so stuck workers can be stopped too
        import httpx
        for _ in range(200):
            try:
                if httpx.get(self.base + "/health", timeout=0.5).status_code == 200:
                    return
            except Exception:
                time.sleep(0.1)
        raise RuntimeError("server did not start")

    def settle(self, limit=90):
        """Wait until /health answers within 1 s. Returns the seconds it took (a stalled worker recovering)."""
        import httpx
        t = time.perf_counter()
        while time.perf_counter() - t < limit:
            try:
                if httpx.get(self.base + "/health", timeout=1).status_code == 200:
                    return time.perf_counter() - t
            except Exception:
                pass
            time.sleep(0.25)
        return float("inf")

    def stop(self):
        import signal
        try:
            os.killpg(self.proc.pid, signal.SIGTERM)
            self.proc.wait(timeout=5)
        except (subprocess.TimeoutExpired, ProcessLookupError):
            pass
        try:
            # a worker whose event loop is blocked ignores SIGTERM
            os.killpg(self.proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        self.proc.wait()
        self.log.close()


def build_loadgen(dest):
    src = Path(__file__).parent / "loadgen"
    subprocess.run(["go", "build", "-o", str(dest), "."], cwd=src, check=True)
    return dest


def run_load(loadgen, base, scen, out_csv, mode="closed", c=16, rate=None, dur=20, warm=3, only=None, seed=1):
    cmd = [str(loadgen), "-url", base, "-scenario", str(scen), "-out", str(out_csv), "-mode", mode,
           "-c", str(c), "-d", f"{dur}s", "-warmup", f"{warm}s", "-seed", str(seed), "-timeout", "60s"]
    if rate:
        cmd += ["-rate", str(rate)]
    if only:
        cmd += ["-only", only]
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError(p.stderr)
    return load_csv(out_csv)


def load_csv(path):
    lat, status, start, names, errs = [], [], [], [], []
    with open(path) as f:
        for row in csv.DictReader(f):
            lat.append(float(row["latency_ms"]))
            status.append(int(row["status"]))
            start.append(float(row["start_ms"]))
            names.append(row["name"])
            errs.append(row["error"])
    return {"lat": np.array(lat), "status": np.array(status), "start": np.array(start), "name": np.array(names),
            "err": errs}


# ---------------------------------------------------------------- statistics

def wilson(k, n, z=1.96):
    if n == 0:
        return (0.0, 0.0)
    p = k / n
    d = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / d
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (max(0.0, centre - half), min(1.0, centre + half))


def bootstrap_ci(x, q, reps=2000, seed=0):
    rng = np.random.default_rng(seed)
    n = len(x)
    if n < 2:
        return (float("nan"), float("nan"))
    idx = rng.integers(0, n, size=(reps, n)) if n * reps <= 10_000_000 else None
    if idx is not None:
        vals = np.percentile(x[idx], q, axis=1)
    else:
        vals = np.array([np.percentile(x[rng.integers(0, n, n)], q) for _ in range(reps)])
    return (float(np.percentile(vals, 2.5)), float(np.percentile(vals, 97.5)))


def summarize(d, duration_s, workers=None):
    lat, st = d["lat"], d["status"]
    n = len(lat)
    ok = (st >= 200) & (st < 400)
    errors = int(n - ok.sum())
    out = {"requests": n, "errors": errors, "error_rate": errors / n if n else 0.0,
           "error_rate_ci95": wilson(errors, n), "throughput_rps": n / duration_s,
           "status_counts": {str(k): int(v) for k, v in zip(*np.unique(st, return_counts=True))}}
    if n == 0:
        return out
    pc = np.percentile(lat, PCTS)
    out.update({f"p{p:g}": float(v) for p, v in zip(PCTS, pc)})
    out.update({
        "min": float(lat.min()), "max": float(lat.max()), "mean": float(lat.mean()),
        "stdev": float(lat.std(ddof=1)) if n > 1 else 0.0,
        "cv": float(lat.std(ddof=1) / lat.mean()) if n > 1 else 0.0,
        "iqr": float(pc[PCTS.index(75)] - pc[PCTS.index(25)]),
        "tail_ratio_p99_p50": float(pc[PCTS.index(99)] / pc[PCTS.index(50)]),
        "p1_ci95": bootstrap_ci(lat, 1), "p50_ci95": bootstrap_ci(lat, 50), "p99_ci95": bootstrap_ci(lat, 99),
        "apdex_100ms": float(((lat <= APDEX_T).sum() + 0.5 * ((lat > APDEX_T) & (lat <= 4 * APDEX_T)).sum()) / n),
        "over_10s": int((lat > 10_000).sum()),
    })
    if workers:
        # Little's Law: mean number in system L = X * W. In a closed loop L must be the worker count.
        out["littles_law_L"] = out["throughput_rps"] * out["mean"] / 1000.0
        out["littles_law_expected"] = workers
    return out


def usl(n, lam, sigma, kappa):
    return lam * n / (1 + sigma * (n - 1) + kappa * n * (n - 1))


def fit_usl(ns, xs):
    ns, xs = np.asarray(ns, float), np.asarray(xs, float)
    p0 = [xs[0], 0.05, 0.001]
    popt, _ = optimize.curve_fit(usl, ns, xs, p0=p0, bounds=([0, 0, 0], [np.inf, 1, 1]), maxfev=20000)
    pred = usl(ns, *popt)
    ss_res = float(((xs - pred) ** 2).sum())
    ss_tot = float(((xs - xs.mean()) ** 2).sum())
    lam, sigma, kappa = map(float, popt)
    n_star = math.sqrt((1 - sigma) / kappa) if kappa > 0 else float("inf")
    return {"lambda": lam, "sigma": sigma, "kappa": kappa, "r2": 1 - ss_res / ss_tot if ss_tot else 1.0,
            "n_star": n_star, "x_max": usl(n_star, *popt) if math.isfinite(n_star) else float(lam / sigma if sigma else "inf")}


def erlang_c(c, a):
    """Probability an arrival waits in M/M/c with offered load a = lambda * S (a < c)."""
    s = sum(a ** k / math.factorial(k) for k in range(c))
    last = a ** c / math.factorial(c) * c / (c - a)
    return last / (s + last)


def mgc_mean_wait(lam, s_mean, s_cv2, c):
    """Allen-Cunneen approximation for M/G/c mean response time (ms)."""
    a = lam * s_mean / 1000.0
    if a >= c:
        return float("inf")
    wq = erlang_c(c, a) * s_mean / (c - a) * (1 + s_cv2) / 2
    return s_mean + wq


def cliffs_delta(a, b):
    a, b = np.asarray(a), np.asarray(b)
    gt = (a[:, None] > b[None, :]).sum()
    lt = (a[:, None] < b[None, :]).sum()
    return float((gt - lt) / (len(a) * len(b)))


# ---------------------------------------------------------------- experiments

SECTIONS = ["endpoints", "mixed", "sweep", "open", "hol", "timing", "stall", "size"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="bench-results")
    ap.add_argument("--quick", action="store_true", help="short runs, for checking the harness")
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--users", type=int, default=200)
    ap.add_argument("--posts", type=int, default=5000)
    ap.add_argument("--sections", default=",".join(SECTIONS), help="comma-separated: " + ",".join(SECTIONS))
    ap.add_argument("--resume", action="store_true", help="keep sections already in summary.json")
    args = ap.parse_args()
    sections = [x for x in args.sections.split(",") if x]

    out = Path(args.out)
    raw = out / "raw"
    raw.mkdir(parents=True, exist_ok=True)
    D = 4 if args.quick else 20      # seconds per measured run
    W = 1 if args.quick else 3       # warm-up seconds
    C = 16                           # clients for the per-endpoint runs
    log = out / "server.log"

    loadgen = build_loadgen(out / "loadgen")
    eng = reset_db()
    counts = seed(eng, args.users, args.posts)
    scen = out / "scenario.json"
    sc = scenario_file(eng, scen)
    mixed_scenario(sc, out / "scenario_mixed.json")

    summary_path = out / "summary.json"
    report = json.loads(summary_path.read_text()) if args.resume and summary_path.exists() else {}
    report["environment"] = {
        "cpus": os.cpu_count(), "python": platform.python_version(), "platform": platform.platform(),
        "postgres": eng.connect().execute(text("SHOW server_version")).scalar(),
        "server": f"uvicorn backend.main:app --workers {args.workers}", "data": counts,
        "duration_s": D, "warmup_s": W, "endpoint_clients": C,
        "note": "load generator, app and Postgres share the same machine",
    }
    for k in ("endpoints", "sweep", "open_loop"):
        report.setdefault(k, {})
    print("seeded", counts, flush=True)

    def save():
        summary_path.write_text(json.dumps(report, indent=2, default=float))

    state = {"srv": None}

    def start(workers=args.workers):
        """Each section starts on a fresh server."""
        if state["srv"]:
            state["srv"].stop()
        state["srv"] = Server(workers, log)
        return state["srv"]

    def after_run():
        """Seconds until /health answers again. A worker still frozen after 20 s is replaced,
        so one stall cannot spill into the next measurement."""
        rec = state["srv"].settle(limit=20)
        restarted = not rec <= 5
        if restarted:
            start()
        return {"recovery_s": rec, "server_restarted": restarted}

    try:
        # 1. every endpoint on its own, closed loop with C clients
        if "endpoints" in sections:
            srv = start()
            for r in sc["requests"]:
                name = r["name"]
                c = 4 if name in ("login", "register") else C
                d = run_load(loadgen, state["srv"].base, scen, raw / f"endpoint_{name}.csv", c=c, dur=D, warm=W, only=name)
                report["endpoints"][name] = summarize(d, D, workers=c) | {"workers": c} | after_run()
                e = report["endpoints"][name]
                print(f"{name:22s} n={e['requests']:6d} rps={e['throughput_rps']:7.1f} p1={e.get('p1', 0):7.2f} "
                      f"p50={e.get('p50', 0):7.2f} p99={e.get('p99', 0):8.2f} err={e['errors']}", flush=True)
            save()

        # 2. realistic mix
        if "mixed" in sections:
            start()
            d = run_load(loadgen, state["srv"].base, out / "scenario_mixed.json", raw / "mixed.csv", c=32, dur=D * 2, warm=W)
            report["mixed"] = summarize(d, D * 2, workers=32) | after_run()
            report["mixed_by_endpoint"] = {n: summarize({k: v[d["name"] == n] if isinstance(v, np.ndarray) else v
                                                         for k, v in d.items()}, D * 2)
                                           for n in sorted(set(d["name"]))}
            save()

        # 3. concurrency sweep -> Universal Scalability Law
        if "sweep" in sections:
            for target in ("feed", "post_read"):
                start()
                rows = []
                for n in [1, 2, 4, 8, 12, 16, 24, 32, 64]:
                    d = run_load(loadgen, state["srv"].base, scen, raw / f"sweep_{target}_c{n}.csv", c=n,
                                 dur=max(3, D // 2), warm=W, only=target)
                    s = summarize(d, max(3, D // 2), workers=n)
                    rows.append({"workers": n, **{k: s.get(k, float("nan")) for k in (
                        "requests", "throughput_rps", "p1", "p50", "p99", "max", "mean", "errors", "over_10s",
                        "littles_law_L")}, **after_run()})
                    print(f"sweep {target} c={n:3d} n={s['requests']} rps={s['throughput_rps']:7.1f} "
                          f"p50={s.get('p50', 0):7.2f} p99={s.get('p99', 0):8.2f} L={s.get('littles_law_L', 0):.1f} "
                          f"recovery={rows[-1]['recovery_s']:.1f}s restarted={rows[-1]['server_restarted']}", flush=True)
                # fit only the points where every client was being served (Little's Law L close to N)
                ok = [r for r in rows if r["requests"] > 0 and r["over_10s"] == 0
                      and abs(r["littles_law_L"] - r["workers"]) <= 0.1 * r["workers"] + 0.5]
                fit = fit_usl([r["workers"] for r in ok], [r["throughput_rps"] for r in ok]) if len(ok) >= 4 else None
                report["sweep"][target] = {"points": rows, "usl": fit, "usl_points": [r["workers"] for r in ok]}
                print("USL", target, fit, flush=True)
            save()

        # 4. open loop (Poisson arrivals) vs an M/G/c model fitted from the single-client run
        if "open" in sections:
            start()
            base1 = load_csv(raw / "sweep_feed_c1.csv")["lat"]
            s_mean, s_cv2 = float(base1.mean()), float(base1.var() / base1.mean() ** 2)
            pts = report["sweep"]["feed"]["points"]
            x_max = max(r["throughput_rps"] for r in pts if r["workers"] in report["sweep"]["feed"].get(
                "usl_points", [r["workers"] for r in pts]))
            c_eff = max(1, round(x_max * s_mean / 1000.0))   # parallel servers implied by capacity x service time
            for frac in [0.25, 0.5, 0.75, 0.9, 1.1]:
                lam = round(frac * x_max, 1)
                d = run_load(loadgen, state["srv"].base, scen, raw / f"open_feed_{int(frac * 100)}.csv", mode="open",
                             rate=lam, dur=D, warm=W, only="feed", seed=7)
                s = summarize(d, D)
                pred = mgc_mean_wait(lam, s_mean, s_cv2, c_eff)
                report["open_loop"][f"{int(frac * 100)}%"] = {
                    "arrival_rate": lam, "utilisation": frac, **{k: s.get(k) for k in
                    ("requests", "throughput_rps", "p1", "p50", "p90", "p99", "p99.9", "max", "mean", "errors",
                     "over_10s")}, "mgc_predicted_mean": pred, "c_eff": c_eff, **after_run()}
                print(f"open {frac:.2f} lam={lam} n={s['requests']} mean={s.get('mean', 0):.2f} pred={pred:.2f} "
                      f"p99={s.get('p99', 0):.2f} err={s['errors']}", flush=True)
            report["open_loop_model"] = {"service_mean_ms": s_mean, "service_cv2": s_cv2, "capacity_rps": x_max,
                                         "c_eff": c_eff}
            save()

        # 5. head-of-line blocking: /health probes while logins (Argon2) run
        if "hol" in sections:
            start()
            hol = json.loads(scen.read_text())
            hol["requests"] = [dict(r, weight=(1 if r["name"] == "login" else 9)) for r in hol["requests"]
                               if r["name"] in ("login", "health")]
            (out / "scenario_hol.json").write_text(json.dumps(hol))
            d = run_load(loadgen, state["srv"].base, out / "scenario_hol.json", raw / "hol.csv", c=8, dur=D, warm=W)
            pick = lambda n: {k: v[d["name"] == n] if isinstance(v, np.ndarray) else v for k, v in d.items()}
            report["head_of_line"] = {"health_alone": report["endpoints"].get("health"),
                                      "health_with_logins": summarize(pick("health"), D),
                                      "logins": summarize(pick("login"), D)}
            after_run()
            print("hol", {k: report["head_of_line"]["health_with_logins"].get(k) for k in ("p50", "p99", "max")}, flush=True)
            save()

        # 6. login timing side channel
        if "timing" in sections:
            start()
            import httpx
            real_user = sc["users"][0]["username"]
            real, fake = [], []
            with httpx.Client(base_url=state["srv"].base, timeout=30) as cl:
                for i in range(30):
                    cl.post("/login", json={"identifier": real_user, "password": "nope"})
                for i in range(150 if args.quick else 500):
                    for ident, bucket in ((real_user, real), (f"no_such_user_{i}", fake)):
                        t = time.perf_counter()
                        cl.post("/login", json={"identifier": ident, "password": "wrong-password"})
                        bucket.append((time.perf_counter() - t) * 1000)
            u, p = stats.mannwhitneyu(real, fake, alternative="two-sided")
            rng = np.random.default_rng(3)
            boots = [np.median(rng.choice(real, len(real))) - np.median(rng.choice(fake, len(fake))) for _ in range(2000)]
            ra, fa = np.array(real), np.array(fake)
            report["timing_side_channel"] = {
                "n_each": len(real), "median_existing_ms": float(np.median(ra)), "median_missing_ms": float(np.median(fa)),
                "p1_existing_ms": float(np.percentile(ra, 1)), "p99_missing_ms": float(np.percentile(fa, 99)),
                "ratio": float(np.median(ra) / np.median(fa)), "mann_whitney_u": float(u), "p_value": float(p),
                "cliffs_delta": cliffs_delta(real, fake),
                "median_diff_ci95_ms": (float(np.percentile(boots, 2.5)), float(np.percentile(boots, 97.5))),
                "classifier_accuracy_threshold": float(max(
                    ((ra > t).sum() + (fa <= t).sum()) / (2 * len(real))
                    for t in np.percentile(real + fake, np.linspace(1, 99, 99))))}
            np.savetxt(raw / "timing_existing_ms.txt", ra)
            np.savetxt(raw / "timing_missing_ms.txt", fa)
            print("timing", report["timing_side_channel"], flush=True)
            save()
    finally:
        if state["srv"]:
            state["srv"].stop()

    # 7. connection-pool stall: one worker, rising concurrency. SQLAlchemy's default pool holds
    #    5 + 10 overflow = 15 connections; the endpoints are `async def` but call the database
    #    synchronously, so past 15 requests in flight the event loop can block on the pool.
    if "stall" in sections:
        stall_rows = []
        for c in [8, 12, 14, 15, 16, 20, 32]:
            srv = Server(1, log)
            try:
                d = run_load(loadgen, srv.base, scen, raw / f"stall_c{c}.csv", c=c, dur=5, warm=0, only="feed")
                s = summarize(d, 5)
                stall_rows.append({"workers": c, "requests": s["requests"], "errors": s["errors"],
                                   "p50": s.get("p50"), "p99": s.get("p99"), "max": s.get("max"),
                                   "over_10s": s.get("over_10s", 0), "recovery_s": srv.settle(limit=60)})
                print("stall", stall_rows[-1], flush=True)
            finally:
                srv.stop()
        report["pool_stall"] = stall_rows
        save()

    # 8. latency vs data size (single worker, one client)
    if "size" in sections and not args.quick:
        size_rows = []
        for n_posts in [1000, 5000, 20000, 50000]:
            seed(eng, args.users, n_posts, like_prob=0.002)
            scenario_file(eng, out / "scenario_size.json")
            srv = Server(1, log)
            try:
                for target in ("feed", "posts_most_liked", "post_read"):
                    d = run_load(loadgen, srv.base, out / "scenario_size.json", raw / f"size_{target}_{n_posts}.csv",
                                 c=1, dur=8, warm=2, only=target)
                    s = summarize(d, 8)
                    size_rows.append({"posts": n_posts, "endpoint": target, "p50": s["p50"], "p99": s["p99"],
                                      "mean": s["mean"]})
                    print(f"size {n_posts} {target} p50={s['p50']:.2f}", flush=True)
            finally:
                srv.stop()
        fits = {}
        for target in ("feed", "posts_most_liked", "post_read"):
            pts = [(r["posts"], r["p50"]) for r in size_rows if r["endpoint"] == target]
            lr = stats.linregress([p for p, _ in pts], [y for _, y in pts])
            fits[target] = {"slope_ms_per_1k_posts": lr.slope * 1000, "intercept_ms": lr.intercept,
                            "r2": lr.rvalue ** 2, "p_value": lr.pvalue}
        with eng.connect() as c:
            plan = "\n".join(r[0] for r in c.execute(text(
                "EXPLAIN ANALYZE SELECT * FROM post_table WHERE published = true "
                "ORDER BY created_at DESC, id LIMIT 11 OFFSET 0")))
        report["data_size"] = {"points": size_rows, "fits": fits, "feed_query_plan": plan}
        save()

    save()
    print("wrote", summary_path)


if __name__ == "__main__":
    main()
