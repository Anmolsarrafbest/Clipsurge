# Copyright (c) 2026 unlimitedera. All Rights Reserved.
"""Learning from the user's choices, with an optional anonymous community model.

What is learned: how much each numeric signal (loudness, hook, goal match, ...) predicts that YOU keep
or share a clip. What can be shared (opt-in, previewed first): only those numbers and a 0/1 label.
Never shared: video, audio, transcript text, titles, links, file names, goals text, project names."""
import base64, hashlib, json, os, threading, time, uuid
from pathlib import Path
import httpx
import numpy as np
from .config import DATA
from . import settings

FEATURES = ["loud_peak", "loud_mean", "hype_words", "speech_pace", "hook", "goal_tags", "goal_text", "length", "chat_ocr"]
PRETTY = {"loud_peak": "loud peaks", "loud_mean": "overall loudness", "hype_words": "excited words", "speech_pace": "fast talking",
          "hook": "a strong opening", "goal_tags": "matching your tags", "goal_text": "matching your description",
          "length": "longer clips", "chat_ocr": "chat or on-screen action"}
SCHEMA = 1
DIR = Path(os.environ.get("CLIPSURGE_LEARN_DIR") or (DATA / "learning")); DIR.mkdir(parents=True, exist_ok=True)
EVENTS, COMM, SHARED, TOKEN = DIR / "events.jsonl", DIR / "community_model.json", DIR / "shared.json", DIR / "token.txt"
_lock = threading.Lock()
_cache = {}

def cfg():
    return {"enabled": True, "use_community": True, "share": False, "url": "", "pubkey": "", **settings.get().get("learning", {})}

# ------------------------------------------------------------------ events
STRENGTH = {"up": 3.0, "down": -3.0, "delete": -2.0, "keep_off": -1.5, "keep_on": 0.5, "upload": 2.0, "schedule": 2.0, "edit": 1.0}

def log_event(project, jid, clip, action):
    """Record one choice. Works even if the clip is deleted afterwards (the numbers are stored with it)."""
    if not cfg()["enabled"] or not clip or not clip.get("feat") or len(clip["feat"]) != len(FEATURES):
        return
    rec = {"t": int(time.time()), "p": project or "inbox", "j": jid, "c": clip["id"], "a": action, "f": clip["feat"],
           "lang": clip.get("lang", ""), "mode": clip.get("mode", "")}
    with _lock, open(EVENTS, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec) + "\n")
    _cache.clear()

def _read():
    if not EVENTS.exists():
        return []
    out = []
    for line in EVENTS.read_text("utf-8").splitlines():
        try: out.append(json.loads(line))
        except Exception: pass
    return out

def dataset(project=None, events=None):
    """One labeled example per clip from everything the user did to it."""
    st = {}
    for e in (events if events is not None else _read()):
        if project and e["p"] != project:
            continue
        s = st.setdefault((e["j"], e["c"]), {"f": e["f"], "vote": 0.0, "keep": 0.0, "acts": {}, "lang": e.get("lang", ""), "mode": e.get("mode", "")})
        a = e["a"]
        if a in ("up", "down"): s["vote"] = STRENGTH[a]
        elif a in ("keep_on", "keep_off"): s["keep"] = STRENGTH[a]
        else: s["acts"][a] = STRENGTH[a]
    keys, X, y, w, meta = [], [], [], [], []
    for k, s in st.items():
        tot = s["vote"] + s["keep"] + sum(s["acts"].values())
        if abs(tot) < 1.0:
            continue
        keys.append(k); X.append(s["f"]); y.append(1.0 if tot > 0 else 0.0); w.append(min(3.0, abs(tot)))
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
        return m if m.get("features") == FEATURES else None
    except Exception:
        return None

def model(project=None):
    """Best available model for this project: yours (project, then all your projects) tuned from the community prior."""
    c = cfg()
    if not c["enabled"]:
        return None
    key = (project, EVENTS.stat().st_mtime if EVENTS.exists() else 0, COMM.stat().st_mtime if COMM.exists() else 0, c["use_community"])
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
    rank = z.argsort().argsort() / max(1, len(z) - 1)
    mu = X.mean(axis=0)
    for i, c in enumerate(cands):
        c["heur"] = (1 - m["alpha"]) * c["heur"] + m["alpha"] * 100 * rank[i]
        contrib = m["w"] * (X[i] - mu)
        top = [(FEATURES[j], float(contrib[j])) for j in np.argsort(-np.abs(contrib))[:3] if abs(contrib[j]) > 0.05]
        c["why"] = {"source": m["source"], "items": [[PRETTY[f], round(v, 2)] for f, v in top]}
    return m

def status(project=None):
    m = model(project); d = dataset(None)
    out = {"enabled": cfg()["enabled"], "labeled": len(d["y"]), "liked": int(d["y"].sum()), "disliked": int(len(d["y"]) - d["y"].sum()),
           "needed": 25, "active": bool(m), "community": bool(community()), "community_info": community() and {k: community().get(k) for k in ("n", "contributors", "trained", "version")}}
    if m:
        out.update(source=m["source"], scope=m["scope"], alpha=round(m["alpha"], 2), auc=None if m["auc"] is None else round(m["auc"], 2),
                   weights=[{"feature": f, "label": PRETTY[f], "w": round(float(x), 2)} for f, x in zip(FEATURES, m["w"])])
    return out

def reset():
    EVENTS.unlink(missing_ok=True); _cache.clear()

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
    pk = cfg()["pubkey"].strip()
    if not pk: return "unsigned"
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    body = json.dumps({k: v for k, v in m.items() if k != "sig"}, sort_keys=True, separators=(",", ":")).encode()
    Ed25519PublicKey.from_public_bytes(base64.b64decode(pk)).verify(base64.b64decode(m.get("sig", "")), body)   # raises if wrong
    return "verified"

def pull():
    r = httpx.get(_base() + "/v1/model", timeout=20); r.raise_for_status()
    m = r.json()
    if m.get("status") == "not_ready": return {"updated": False, "reason": m.get("reason", "The community model is not ready yet")}
    if m.get("features") != FEATURES: return {"updated": False, "reason": "The community model uses a different signal set. Update Clipsurge."}
    trust = _verify(m)
    COMM.write_text(json.dumps(m), "utf-8"); _cache.clear()
    return {"updated": True, "trust": trust, "n": m.get("n"), "contributors": m.get("contributors")}

def forget():
    """Ask the server to delete everything contributed from this install, then clear the local sent-list."""
    r = httpx.request("DELETE", _base() + "/v1/mine", json={"owner": owner()}, timeout=20); r.raise_for_status()
    SHARED.unlink(missing_ok=True)
    return r.json()
