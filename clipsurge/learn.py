# Copyright (c) 2026 unlimitedera. All Rights Reserved.
"""Learning from the user's choices, with an optional anonymous community model.

What is learned: how much each numeric signal (loudness, hook, goal match, ...) predicts that YOU keep
or share a clip. What can be shared (opt-in, previewed first): only those numbers and a 0/1 label.
Never shared: video, audio, transcript text, titles, links, file names, goals text, project names."""
import base64, calendar, hashlib, json, os, shutil, threading, time, uuid
from pathlib import Path
import httpx
import numpy as np
from .config import DATA
from . import settings

FEATURES = ["loud_peak", "loud_mean", "hype_words", "speech_pace", "hook", "goal_tags", "goal_text", "length", "chat_ocr", "sem_interest", "sem_goal", "sound_event", "motion"]
PRETTY = {"loud_peak": "loud peaks", "loud_mean": "overall loudness", "hype_words": "excited words", "speech_pace": "fast talking",
          "hook": "a strong opening", "goal_tags": "matching your tags", "goal_text": "matching your description",
          "length": "longer clips", "chat_ocr": "chat or on-screen action", "sem_interest": "what it is about", "sem_goal": "meaning close to your goals", "sound_event": "laughter, cheering or shouting", "motion": "a lot happening on screen"}
SCHEMA = 3
DIR = Path(os.environ.get("CLIPSURGE_LEARN_DIR") or (DATA / "learning")); DIR.mkdir(parents=True, exist_ok=True)
EVENTS, COMM, SHARED, TOKEN = DIR / "events.jsonl", DIR / "community_model.json", DIR / "shared.json", DIR / "token.txt"
_lock = threading.Lock()
_cache = {}

def cfg():
    return {"enabled": True, "use_community": True, "share": False, "url": "", "pubkey": "", "allow_unsigned": False, **settings.get().get("learning", {})}

# ------------------------------------------------------------------ events
STRENGTH = {"up": 3.0, "down": -3.0, "delete": -2.0, "keep_off": -1.5, "keep_on": 0.5, "upload": 2.0, "schedule": 2.0, "edit": 1.0, "comment": -2.0}

def _pad(f):
    """Clips made before the meaning signals existed have 9 numbers: the two new ones count as unknown (0)."""
    f = list(f or [])
    return f + [0.0] * (len(FEATURES) - len(f)) if 0 < len(f) <= len(FEATURES) else None

def log_event(project, jid, clip, action):
    """Record one choice. Works even if the clip is deleted afterwards (the numbers are stored with it)."""
    if not cfg()["enabled"] or not clip or not _pad(clip.get("feat")):
        return
    rec = {"t": int(time.time()), "p": project or "inbox", "j": jid, "c": clip["id"], "a": action, "f": _pad(clip["feat"]),
           "lang": clip.get("lang", ""), "mode": clip.get("mode", "")}
    with _lock, open(EVENTS, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec) + "\n"); f.flush()
        try: os.fsync(f.fileno())
        except OSError: pass
    _cache.clear()

def _read():
    if not EVENTS.exists():
        return []
    out = []
    for line in EVENTS.read_text("utf-8").splitlines():
        try: out.append(json.loads(line))
        except Exception: pass
    return out

MIN_RESULTS = 8          # posted clips with readable results before outcomes are used
MIN_AGE_DAYS = 3         # views are still climbing before this

def _spearman(a, b):
    a, b = np.asarray(a, float), np.asarray(b, float)
    if len(a) < 5 or a.std() == 0 or b.std() == 0: return None
    ra, rb = _rank(a), _rank(b)                       # equal values share a rank
    return float(np.corrcoef(ra, rb)[0, 1])

def _rank(v):
    """0-based ranks; equal values get their average rank (the same on every computer)."""
    v = np.asarray(v, float); order = np.argsort(v, kind="stable"); xs = v[order]; r = np.empty(len(v)); i = 0
    while i < len(v):
        j = i
        while j + 1 < len(v) and xs[j + 1] - xs[i] <= 1e-9 * max(1.0, abs(xs[i])): j += 1
        r[order[i:j + 1]] = (i + j) / 2; i = j + 1
    return r

def _pctl(vals):
    v = np.asarray(vals, float)
    return (_rank(v) / max(1, len(v) - 1)) if len(v) > 1 else np.array([0.5])

def outcomes():
    """Real results of clips you posted, joined to the numbers the clip had when it was found.
    Performance = views per day (first 14 days) and like rate, compared with YOUR other uploads, so a small
    channel is judged fairly. Returns {"rows": [...], "labels": {(jid, cid): (0/1, weight)}, "stats": {...}}."""
    out = {"rows": [], "labels": {}, "stats": {"posted": 0, "readable": 0, "private": 0, "too_new": 0, "no_numbers": 0}}
    if not settings.get().get("youtube", {}).get("learn", True): out["stats"]["off"] = True; return out
    try:
        from . import insights, jobs
        db = insights._load().get("videos", {}); tr = insights.tracked()
    except Exception:
        return out
    now = time.time(); jobcache = {}; rows = []
    out["stats"]["posted"] = len(tr)
    for v, t in tr.items():
        st = db.get(v) or {}
        if st.get("views") is None: continue
        if st.get("privacy") in ("private", "unreadable"): out["stats"]["private"] += 1; continue
        try: age = (now - calendar.timegm(time.strptime(st["published"][:19], "%Y-%m-%dT%H:%M:%S"))) / 86400
        except Exception: age = None
        if age is None or age < MIN_AGE_DAYS: out["stats"]["too_new"] += 1; continue
        jid, cid = t["jid"], t["cid"]
        if jid not in jobcache:
            try: jobcache[jid] = jobs.load(jid)
            except Exception: jobcache[jid] = None
        job = jobcache[jid]
        clip = next((c for c in (job or {}).get("clips", []) if str(c["id"]) == str(cid)), None)
        rec = _ledger().get(v) or {}
        feat = (_pad(clip.get("feat")) if clip else None) or rec.get("feat")          # the saved copy still counts after the video is deleted
        if not feat: out["stats"]["no_numbers"] += 1; continue
        clip = clip or {"score": rec.get("score"), "lang": rec.get("lang", ""), "mode": rec.get("mode", "")}
        views = max(0, int(st.get("views") or 0)); likes = max(0, int(st.get("likes") or 0))
        fixed = None
        try: fixed = insights.views_at(v, min(age, 7.0))            # the same first-week yardstick for every clip
        except Exception: pass
        if fixed is not None: views = int(round(fixed))
        rows.append({"jid": jid, "cid": cid, "project": (job or {}).get("project") or rec.get("project", "inbox"), "feat": feat, "score": clip.get("score"),
                     "lang": clip.get("lang", ""), "mode": clip.get("mode", ""), "views": views, "likes": likes, "age": round(age, 1),
                     "rate": np.log1p(views / min(age, 7.0 if fixed is not None else 14.0)), "like_rate": (likes / views) if views >= 50 else None})
    out["stats"]["readable"] = len(rows)
    if len(rows) >= 3:
        pr = _pctl([r["rate"] for r in rows])
        has = [i for i, r in enumerate(rows) if r["like_rate"] is not None]
        pl = dict(zip(has, _pctl([rows[i]["like_rate"] for i in has]))) if len(has) >= 3 else {}
        for i, r in enumerate(rows):
            r["perf"] = float(0.75 * pr[i] + 0.25 * pl.get(i, pr[i]))
    for r in rows: r.setdefault("perf", 0.5)
    out["rows"] = rows
    if len(rows) >= MIN_RESULTS:
        for r in rows:
            if r["perf"] >= 0.6: out["labels"][(r["jid"], r["cid"])] = (1, min(4.0, 2 + 4 * (r["perf"] - 0.5)), r)
            elif r["perf"] <= 0.4: out["labels"][(r["jid"], r["cid"])] = (0, min(4.0, 2 + 4 * (0.5 - r["perf"])), r)
    return out

def dataset(project=None, events=None):
    """One labeled example per clip from everything the user did to it."""
    st = {}
    for e in (events if events is not None else _read()):
        if project and e["p"] != project:
            continue
        if len(e.get("f", [])) != len(FEATURES):          # recorded with an older set of signals
            continue
        s = st.setdefault((e["j"], e["c"]), {"f": e["f"], "vote": 0.0, "keep": 0.0, "acts": {}, "lang": e.get("lang", ""), "mode": e.get("mode", "")})
        a = e["a"]
        if a in ("up", "down"): s["vote"] = STRENGTH[a]
        elif a in ("keep_on", "keep_off"): s["keep"] = STRENGTH[a]
        else: s["acts"][a] = STRENGTH[a]
    for k, (lab, wt, r) in outcomes()["labels"].items():          # what really happened beats opinions
        if project and r["project"] != project: continue
        s = st.setdefault(k, {"f": r["feat"], "vote": 0.0, "keep": 0.0, "acts": {}, "lang": r["lang"], "mode": r["mode"]})
        s["acts"]["outcome"] = (wt if lab else -wt) * 1.5
    keys, X, y, w, meta = [], [], [], [], []
    for k, s in st.items():
        tot = s["vote"] + s["keep"] + sum(s["acts"].values())
        if abs(tot) < 1.0:
            continue
        keys.append(k); X.append(s["f"]); y.append(1.0 if tot > 0 else 0.0); w.append(min(4.0, abs(tot)))
        meta.append({"lang": s["lang"], "mode": s["mode"]})
    X = np.array(X, float).reshape(-1, len(FEATURES))
    return {"keys": keys, "X": X, "y": np.array(y), "w": np.array(w), "meta": meta}

# ------------------------------------------------------------------ model
def fit(X, y, w, w0=None, b0=0.0, lam=1.0, iters=80):
    """Weighted logistic regression (Newton steps). L2 pulls toward the prior (community model, or zero)."""
    n, d = X.shape
    A = np.hstack([X, np.ones((n, 1))])
    prior = np.zeros(d + 1) if w0 is None else np.append(np.asarray(w0, float), b0)
    th = prior.copy()
    R = np.eye(d + 1) * lam; R[-1, -1] = 0.01
    for _ in range(iters):
        p = 1 / (1 + np.exp(-np.clip(A @ th, -30, 30)))
        g = A.T @ (w * (p - y)) + R @ (th - prior)
        H = (A.T * (w * p * (1 - p) + 1e-6)) @ A + R
        step = np.linalg.solve(H, g)
        th -= step
        if np.abs(step).max() < 1e-7: break
    return th[:-1], float(th[-1])

def auc(score, y):
    pos, neg = score[y == 1], score[y == 0]
    if len(pos) == 0 or len(neg) == 0: return None
    return float(np.mean([(p > n) + 0.5 * (p == n) for p in pos for n in neg]))

def cv_auc(X, y, w, w0, b0, lam, k=5):
    n = len(y)
    if n < 20 or y.sum() < 4 or (n - y.sum()) < 4: return None
    idx = np.random.RandomState(0).permutation(n); sc = np.zeros(n)
    for f in range(k):
        te = idx[f::k]; tr = np.setdiff1d(idx, te)
        if y[tr].sum() < 2 or (len(tr) - y[tr].sum()) < 2: return None
        a, b = fit(X[tr], y[tr], w[tr], w0, b0, lam)
        sc[te] = X[te] @ a + b
    return auc(sc, y)

def community():
    try:
        m = json.loads(COMM.read_text("utf-8"))
        if m.get("features") != FEATURES: return None
        if m.get("_trust") != "verified" and not cfg().get("allow_unsigned"): return None     # unverified models are never used unless you allowed it
        return m
    except Exception:
        return None

def model(project=None):
    """Best available model for this project: yours (project, then all your projects) tuned from the community prior."""
    c = cfg()
    if not c["enabled"]:
        return None
    _ins = DATA / "insights.json"
    key = (project, _ins.stat().st_mtime if _ins.exists() else 0, EVENTS.stat().st_mtime if EVENTS.exists() else 0, COMM.stat().st_mtime if COMM.exists() else 0, c["use_community"])
    if key in _cache: return _cache[key]
    com = community() if c["use_community"] else None
    w0 = np.array(com["w"]) if com else None; b0 = com["b"] if com else 0.0
    ev = _read(); res = None
    for scope, proj in (("project", project), ("all your projects", None)):
        d = dataset(proj, ev)
        n = len(d["y"])
        if n >= 25 and d["y"].sum() >= 5 and (n - d["y"].sum()) >= 5:
            lam = 2.0 if com else 1.0
            w, b = fit(d["X"], d["y"], d["w"], w0, b0, lam)
            a = min(0.7, n / 150)
            if com: a = max(a, 0.25)
            res = {"w": w, "b": b, "alpha": a, "n": n, "pos": int(d["y"].sum()), "scope": scope,
                   "source": "you+community" if com else "you", "auc": cv_auc(d["X"], d["y"], d["w"], w0, b0, lam)}
            break
    if res is None and com:
        res = {"w": np.array(com["w"]), "b": com["b"], "alpha": 0.25, "n": 0, "pos": 0, "scope": "community", "source": "community", "auc": com.get("auc")}
    _cache[key] = res
    return res

def apply(cands, project=None):
    """Re-rank candidates (each has c['feat'] and c['heur']). Rank-based, so calibration never matters."""
    m = model(project)
    if not m or len(cands) < 4:
        return None
    X = np.array([c["feat"] for c in cands], float)
    z = X @ m["w"] + m["b"]
    rank = _rank(z) / max(1, len(z) - 1)
    mu = X.mean(axis=0)
    for i, c in enumerate(cands):
        c["heur"] = (1 - m["alpha"]) * c["heur"] + m["alpha"] * 100 * rank[i]
        contrib = m["w"] * (X[i] - mu)
        top = [(FEATURES[j], float(contrib[j])) for j in np.argsort(-np.abs(contrib))[:3] if abs(contrib[j]) > 0.05]
        c["why"] = {"source": m["source"], "items": [[PRETTY[f], round(v, 2)] for f, v in top]}
    return m

def results_report():
    """Is Clipsurge actually right? Two honest checks, in plain terms."""
    o = outcomes(); rows = o["rows"]; st = o["stats"]
    rep_ = {"posted": st["posted"], "readable": st["readable"], "private": st["private"], "too_new": st["too_new"],
            "needed": MIN_RESULTS, "used": len(o["labels"]), "off": bool(st.get("off")), "rho": None, "verdict": None}
    sc = [(r["score"], r["perf"]) for r in rows if r["score"] is not None]
    if len(sc) >= MIN_RESULTS:
        rho = _spearman([a for a, _ in sc], [b for _, b in sc]); rep_["rho"] = None if rho is None else round(rho, 2)
        if rho is not None:
            rep_["verdict"] = ("Clipsurge's score predicts how your clips perform" if rho >= 0.3 else
                               "Its score only weakly predicts results so far" if rho >= 0.1 else
                               "Its score does not predict results yet. More data and the learning should help" if rho > -0.1 else
                               "Its score is working against your results. Learning from results will correct this")
    # how often are Clipsurge's picks something you actually liked, earlier vs recently
    by = {}
    for e in _read():
        by[(e["j"], e["c"])] = max(by.get((e["j"], e["c"]), 0), e["t"])
    d = dataset(None); items = sorted([(by.get(k, 0), y) for k, y in zip(d["keys"], d["y"])])
    q = {"n": len(items), "overall": None, "earlier": None, "recent": None}
    if items:
        ys = [y for _, y in items]; q["overall"] = round(float(np.mean(ys)), 2)
        if len(ys) >= 30: q["earlier"], q["recent"] = round(float(np.mean(ys[:-15])), 2), round(float(np.mean(ys[-15:])), 2)
    rep_["pick_quality"] = q
    bands = {"top 3 picks": [0, 0], "picks 4 to 6": [0, 0], "picks 7 and lower": [0, 0]}      # clip id = rank at the time it was found
    for (jid, cid), y in zip(d["keys"], d["y"]):
        try: r = int(cid)
        except Exception: continue
        k = "top 3 picks" if r <= 3 else "picks 4 to 6" if r <= 6 else "picks 7 and lower"
        bands[k][0] += 1; bands[k][1] += int(y)
    rep_["by_rank"] = [{"band": k, "n": n, "liked": round(l / n, 2) if n else None} for k, (n, l) in bands.items()]
    return rep_

def status(project=None):
    m = model(project); d = dataset(None)
    try:
        from . import insights; insights.refresh()
    except Exception: pass
    out = {"enabled": cfg()["enabled"], "labeled": len(d["y"]), "liked": int(d["y"].sum()), "disliked": int(len(d["y"]) - d["y"].sum()),
           "needed": 25, "active": bool(m), "community": bool(community()), "community_info": community() and {k: community().get(k) for k in ("n", "contributors", "trained", "version", "_trust")}}
    if m:
        out.update(source=m["source"], scope=m["scope"], alpha=round(m["alpha"], 2), auc=None if m["auc"] is None else round(m["auc"], 2),
                   weights=[{"feature": f, "label": PRETTY[f], "w": round(float(x), 2)} for f, x in zip(FEATURES, m["w"])])
    try: out["storage"] = storage()
    except Exception as e: out["storage"] = {"error": str(e)[:80]}
    try: out["results"] = results_report()
    except Exception as e: out["results"] = {"error": str(e)[:80]}
    try:
        from . import feedback; out["comments"] = feedback.summary(project)
    except Exception as e: out["comments"] = {"error": str(e)[:80]}
    return out

def reset():
    """Start fresh without losing anything: the old choices move to data/learning/archive."""
    if EVENTS.exists() and EVENTS.stat().st_size:
        ARCHIVE.mkdir(parents=True, exist_ok=True); stamp = time.strftime('%Y%m%d-%H%M%S'); dest = ARCHIVE / f"events-{stamp}.jsonl"; n = 1
        while dest.exists():                       # two resets in the same second: never overwrite the earlier archive
            n += 1; dest = ARCHIVE / f"events-{stamp}-{n}.jsonl"
        shutil.move(str(EVENTS), str(dest))
    else: EVENTS.unlink(missing_ok=True)
    _cache.clear()

# ------------------------------------------------------------------ permanent local storage (nothing here is ever sent anywhere)
RESULTS, ARCHIVE, BACKUPS = DIR / "results.json", DIR / "archive", DIR / "backups"

def _atomic(path, text):
    tmp = path.with_suffix(path.suffix + ".tmp"); tmp.write_text(text, "utf-8")
    for _ in range(40):
        try: tmp.replace(path); return
        except PermissionError: time.sleep(0.05)

def _ledger():
    try: return json.loads(RESULTS.read_text("utf-8"))
    except Exception: return {}

def snapshot_results():
    """Keep a permanent copy of how each posted clip did, together with the numbers it had when it was picked.
    It survives deleting the video, the clip or the project. Returns how many records changed."""
    try: from . import insights, jobs
    except Exception: return 0
    db = insights._load().get("videos", {}); tr = insights.tracked(); led = _ledger(); changed = 0; now = int(time.time())
    for v, t in tr.items():
        st = db.get(v) or {}
        if st.get("views") is None or st.get("privacy") in ("private", "unreadable", "removed"): continue
        rec = led.get(v) or {}
        if not rec.get("feat"):
            try: job = jobs.load(t["jid"]); clip = next((c for c in job.get("clips", []) if str(c["id"]) == str(t["cid"])), None)
            except Exception: job, clip = {}, None
            if clip and _pad(clip.get("feat")):
                rec.update(feat=_pad(clip["feat"]), lang=clip.get("lang", ""), mode=clip.get("mode", ""), score=clip.get("score"),
                           dur=round(clip["end"] - clip["start"], 1), project=job.get("project", ""))
        if not rec.get("feat"): continue                           # nothing to learn from
        before = json.dumps(rec, sort_keys=True)
        rec.update(vid=v, jid=t["jid"], cid=t["cid"], published=st.get("published"), views=st.get("views"), likes=st.get("likes"), comments=st.get("comments"), title_len=len((t.get("title") or "").split()))
        try: age = (now - calendar.timegm(time.strptime(st["published"][:19], "%Y-%m-%dT%H:%M:%S"))) / 86400
        except Exception: age = None
        for d in (1, 3, 7):                                        # frozen the first time each day mark is reached
            if age is not None and age >= d and rec.get(f"views_{d}d") is None:
                x = None
                try: x = insights.views_at(v, d)
                except Exception: pass
                if x is not None: rec[f"views_{d}d"] = int(round(x))
        sn = rec.setdefault("snaps", [])
        if not sn or now - sn[-1][0] >= 6 * 3600: sn.append([now, st.get("views"), st.get("likes")]); del sn[:-80]
        if json.dumps(rec, sort_keys=True) != before: led[v] = rec; changed += 1
    if changed: _atomic(RESULTS, json.dumps(led, ensure_ascii=False))
    return changed

def backup_if_due(keep=14):
    """One dated copy of everything per day, kept for two weeks, in data/learning/backups."""
    day = time.strftime("%Y%m%d"); d = BACKUPS / day
    files = [f for f in (EVENTS, RESULTS, SHARED, TOKEN) if f.exists()]
    if d.exists() or not files: return False
    d.mkdir(parents=True, exist_ok=True)
    for f in files: shutil.copy2(f, d / f.name)
    for old in sorted(p for p in BACKUPS.iterdir() if p.is_dir())[:-keep]: shutil.rmtree(old, ignore_errors=True)
    return True

def start_background(every_hours=3):
    def loop():
        time.sleep(120)
        while True:
            try: snapshot_results(); backup_if_due()
            except Exception: pass
            time.sleep(every_hours * 3600)
    threading.Thread(target=loop, daemon=True, name="learning-keeper").start()

def storage():
    ev = _read(); led = _ledger()
    files = [p for p in DIR.rglob("*") if p.is_file()]
    bk = sorted(p.name for p in BACKUPS.iterdir() if p.is_dir()) if BACKUPS.exists() else []
    return {"dir": str(DIR), "events": len(ev), "since": min([e["t"] for e in ev], default=None), "results": len(led),
            "backups": len(bk), "last_backup": bk[-1] if bk else None, "archived": len(list(ARCHIVE.glob("*.jsonl"))) if ARCHIVE.exists() else 0,
            "bytes": sum(p.stat().st_size for p in files), "sharing": bool(cfg()["share"] and cfg()["url"].strip())}

def export_bundle(kind="backup"):
    """backup: everything, to restore on this or another PC (contains your private token, keep it safe).
    shareable: the anonymous numbers only (the same fields that sharing would send), ready to upload to a server later."""
    base = {"app": "Clipsurge", "kind": kind, "schema": SCHEMA, "features": FEATURES, "exported": time.strftime("%Y-%m-%dT%H:%M:%S")}
    if kind == "shareable":
        d = dataset(None)
        recs = [{"f": [round(float(v), 3) for v in x], "y": int(y), "w": round(float(w), 1), "lang": m["lang"], "mode": m["mode"]}
                for x, y, w, m in zip(d["X"], d["y"], d["w"], d["meta"])]
        return {**base, "owner": owner(), "records": recs}
    owner()
    fb = DIR / "feedback.jsonl"; notes = []
    if fb.exists():
        for line in fb.read_text("utf-8").splitlines():
            try: notes.append(json.loads(line))
            except Exception: pass
    return {**base, "owner": owner(), "token": TOKEN.read_text("utf-8"), "events": _read(), "results": _ledger(), "comments": notes}

def import_bundle(b):
    """Merge a backup into this PC. Nothing is overwritten or duplicated."""
    if not isinstance(b, dict) or b.get("app") != "Clipsurge": raise ValueError("This is not a Clipsurge export")
    if b.get("kind") != "backup": raise ValueError("This file is the anonymous export for a server. To restore, use a backup file.")
    have = {(e["t"], e["j"], e["c"], e["a"]) for e in _read()}; added = 0
    with _lock, open(EVENTS, "a", encoding="utf-8") as f:
        for e in b.get("events", []):
            try: key = (e["t"], e["j"], e["c"], e["a"])
            except Exception: continue
            if key not in have and len(_pad(e.get("f")) or []) == len(FEATURES):
                e["f"] = _pad(e["f"]); f.write(json.dumps(e) + "\n"); have.add(key); added += 1
    led = _ledger(); new = 0
    for v, rec in (b.get("results") or {}).items():
        if v not in led or len(rec.get("snaps", [])) > len(led[v].get("snaps", [])): led[v] = rec; new += 1
    if new: _atomic(RESULTS, json.dumps(led, ensure_ascii=False))
    if b.get("token") and not TOKEN.exists(): TOKEN.write_text(b["token"], "utf-8")
    fb = DIR / "feedback.jsonl"; have_c = set(); nc = 0
    if fb.exists():
        for line in fb.read_text("utf-8").splitlines():
            try: r = json.loads(line); have_c.add((r["t"], r["j"], r["c"], r["text"]))
            except Exception: pass
    with open(fb, "a", encoding="utf-8") as f:
        for r in b.get("comments") or []:
            try: key = (r["t"], r["j"], r["c"], r["text"])
            except Exception: continue
            if key not in have_c: f.write(json.dumps(r, ensure_ascii=False) + "\n"); have_c.add(key); nc += 1
    _cache.clear(); return {"events_added": added, "results_added": new, "comments_added": nc}

# ------------------------------------------------------------------ community sharing
def owner():
    if not TOKEN.exists(): TOKEN.write_text(uuid.uuid4().hex + uuid.uuid4().hex, "utf-8")
    return hashlib.sha256(TOKEN.read_text("utf-8").encode()).hexdigest()

def _shared(): 
    try: return set(json.loads(SHARED.read_text("utf-8")))
    except Exception: return set()

def payload():
    """Exactly what would be uploaded: numbers and a 0/1 label per clip. Nothing else."""
    d = dataset(None); done = _shared(); recs = []; keys = []
    for k, x, y, w, m in zip(d["keys"], d["X"], d["y"], d["w"], d["meta"]):
        h = hashlib.sha256(f"{k[0]}|{k[1]}".encode()).hexdigest()[:20]
        if h in done: continue
        recs.append({"f": [round(float(v), 3) for v in x], "y": int(y), "w": round(float(w), 1), "lang": m["lang"], "mode": m["mode"]}); keys.append(h)
    return {"schema": SCHEMA, "features": FEATURES, "owner": owner(), "records": recs}, keys

def _base():
    u = cfg()["url"].strip().rstrip("/")
    if not u: raise RuntimeError("Set the community server address first")
    return u

def contribute():
    p, keys = payload()
    if not p["records"]: return {"sent": 0}
    r = httpx.post(_base() + "/v1/contribute", json=p, timeout=30); r.raise_for_status()
    SHARED.write_text(json.dumps(sorted(_shared() | set(keys))), "utf-8")
    return {"sent": len(p["records"]), **r.json()}

def maybe_contribute():
    c = cfg()
    if c["share"] and c["url"]:
        try:
            p, _ = payload()
            if len(p["records"]) >= 10: contribute()
        except Exception: pass

def _verify(m):
    """'verified' when the server's signature matches the public key you entered, 'unsigned' when there is no key, 'bad' when it does not match."""
    pk = cfg()["pubkey"].strip()
    if not pk: return "unsigned"
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    body = json.dumps({k: v for k, v in m.items() if k not in ("sig", "_trust")}, sort_keys=True, separators=(",", ":")).encode()
    try: Ed25519PublicKey.from_public_bytes(base64.b64decode(pk)).verify(base64.b64decode(m.get("sig", "")), body)
    except Exception: return "bad"
    return "verified"

def pull():
    r = httpx.get(_base() + "/v1/model", timeout=20); r.raise_for_status()
    m = r.json()
    if m.get("status") == "not_ready": return {"updated": False, "reason": m.get("reason", "The community model is not ready yet")}
    if m.get("features") != FEATURES: return {"updated": False, "reason": "The community model uses a different signal set. Update Clipsurge."}
    trust = _verify(m)
    if trust == "bad":
        return {"updated": False, "trust": trust, "reason": "The model's signature does not match the server public key. It was not saved or used."}
    if trust == "unsigned" and not cfg().get("allow_unsigned"):
        return {"updated": False, "trust": trust, "reason": "No server public key is set, so the model cannot be checked. It was not saved or used. Enter the key from the server owner, or tick \"Use a model that cannot be checked\"."}
    m["_trust"] = trust
    COMM.write_text(json.dumps(m), "utf-8"); _cache.clear()
    return {"updated": True, "trust": trust, "n": m.get("n"), "contributors": m.get("contributors")}

def forget():
    """Ask the server to delete everything contributed from this install, then clear the local sent-list."""
    r = httpx.request("DELETE", _base() + "/v1/mine", json={"owner": owner()}, timeout=20); r.raise_for_status()
    SHARED.unlink(missing_ok=True)
    return r.json()
