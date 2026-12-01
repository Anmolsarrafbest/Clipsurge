# Copyright (c) 2026 unlimitedera. All Rights Reserved.
"""Competitor transcripts (experimental). Reads the captions of competitors' shorts and learns what the words of a standout short
look like compared with the rest. The result is a small text model that nudges Clipsurge's clip picking, but only when it
passes a check on channels it was not trained on. Captions come from YouTube (no video is downloaded). Everything stays on this PC."""
import json, re, statistics, threading, time
import numpy as np
from . import semantic
from .config import DATA

STORE = DATA / "competitor_text.json"; MODEL = DATA / "competitor_text_model.json"
_lock = threading.Lock(); _mcache = {"t": 0, "m": None}
MIN_AUC = 0.58           # below this the model is shown but never used
POS, NEG = 2.0, 1.0      # standout = at least twice the channel's usual; ordinary = below its usual. The grey zone in between is left out.

def _load():
    try: return json.loads(STORE.read_text("utf-8"))
    except Exception: return {}

def _save(d):
    with _lock:
        tmp = STORE.with_suffix(".tmp"); tmp.write_text(json.dumps(d, ensure_ascii=False), "utf-8")
        for _ in range(30):
            try: tmp.replace(STORE); return
            except PermissionError: time.sleep(0.05)

# ------------------------------------------------------------------ captions
def parse_json3(raw):
    """YouTube json3 captions -> [(seconds, text)]."""
    d = json.loads(raw); out = []
    for ev in d.get("events", []):
        t = "".join(s.get("utf8", "") for s in ev.get("segs", []) or []).replace("\n", " ").strip()
        if t and ev.get("tStartMs") is not None: out.append((ev["tStartMs"] / 1000, t))
    return out

def _pick(info):
    for src in (info.get("subtitles") or {}, info.get("automatic_captions") or {}):
        if not src: continue
        key = next((k for k in src if k.endswith("-orig")), None) or next((k for k in (info.get("language"), "en", "ar") if k and k in src), None) \
              or (next(iter(src)) if src is info.get("subtitles") else None)
        if key:
            f = next((x for x in src[key] if x.get("ext") == "json3"), None)
            if f: return key, f["url"]
    return None, None

def fetch(vid):
    import yt_dlp
    try:
        with yt_dlp.YoutubeDL({"quiet": True, "skip_download": True, "no_warnings": True, "socket_timeout": 15}) as y:
            info = y.extract_info("https://www.youtube.com/watch?v=" + vid, download=False)
            lang, url = _pick(info)
            if not url: return {"none": int(time.time()), "why": "no captions"}
            lines = parse_json3(y.urlopen(url).read().decode("utf-8", "ignore"))
    except Exception as e:
        return {"none": int(time.time()), "why": f"{type(e).__name__}"[:40], "retry": True}
    if len(lines) < 2: return {"none": int(time.time()), "why": "empty"}
    return summarize(lines, lang)

def summarize(lines, lang=""):
    text = " ".join(t for _, t in lines); n = len(text.split()); dur = max(lines[-1][0] - lines[0][0], 5.0)
    hook = " ".join(t for s, t in lines if s - lines[0][0] < 6.0).split()
    hook = " ".join(hook[:22]); first = re.split(r"(?<=[.!?؟])\s", hook)[0]
    return {"t": text[:2500], "hook": hook, "hook_words": len(first.split()), "q": bool(re.search(r"[?؟]", first)), "wps": round(n / dur, 2), "words": n, "lang": lang}

def collect(vids, prog=None, workers=4, maxn=400):
    """Fetch captions for [(video_id, ...)] that are not stored yet (failures are retried after a week, temporary errors after a day)."""
    from concurrent.futures import ThreadPoolExecutor
    db = _load(); now = time.time()
    need = [v for v in vids if v not in db or (db[v].get("none") and now - db[v]["none"] > (86400 if db[v].get("retry") else 7 * 86400))][:maxn]
    done = [0]
    def one(v):
        r = fetch(v); db[v] = r; done[0] += 1
        if prog and done[0] % 3 == 0: prog(done[0], len(need))
    with ThreadPoolExecutor(workers) as ex: list(ex.map(one, need))
    _save(db); return {"fetched": len(need), "ok": sum(1 for v in need if not db[v].get("none")), "missing": sum(1 for v in need if db[v].get("none"))}

# ------------------------------------------------------------------ the model
def auc(score, y):
    s = np.asarray(score, float); y = np.asarray(y, int); p, n = s[y == 1], s[y == 0]
    if not len(p) or not len(n): return None
    r = (p[:, None] > n[None, :]).sum() + 0.5 * (p[:, None] == n[None, :]).sum()
    return float(r / (len(p) * len(n)))

def ridge(X, y, lam):
    """Ridge regression on +1/-1 labels, classes balanced. Plain and hard to overfit with this little data."""
    y = np.where(np.asarray(y) == 1, 1.0, -1.0); w = np.where(y > 0, 0.5 / max(1, (y > 0).sum()), 0.5 / max(1, (y < 0).sum())) * len(y)
    Xb = np.hstack([X, np.ones((len(X), 1))]); A = Xb.T @ (Xb * w[:, None]) + lam * np.eye(Xb.shape[1]); A[-1, -1] -= lam
    return np.linalg.solve(A, Xb.T @ (w * y))

def predict(beta, X): return np.hstack([X, np.ones((len(X), 1))]) @ beta

def loco(X, y, groups, lam):
    """Train on all channels but one, test on the one left out. Returns {channel: AUC}."""
    res = {}
    for g in sorted(set(groups)):
        te = np.array([x == g for x in groups]); yt = y[te]
        if te.all() or yt.sum() < 3 or (1 - yt).sum() < 3: continue
        a = auc(predict(ridge(X[~te], y[~te], lam), X[te]), yt)
        if a is not None: res[g] = a
    return res

def _hand(rec):
    return [min(rec.get("wps", 0), 6) / 3, min(rec.get("hook_words", 0), 30) / 15, 1.0 if rec.get("q") else 0.0]

def features(recs):
    E = semantic.embed([r["t"][:1200] for r in recs])
    return np.hstack([np.asarray(E, float), np.array([_hand(r) for r in recs], float)])

def train(comp, own=None, prog=None):
    """comp: {channel_id: {"name", "videos": [{id, dur, ratio, ...}]}}; own: your shorts. Returns a report; saves the model when it is worth using."""
    db = _load(); rows = []
    for cid, d in comp.items():
        for v in d.get("videos", []):
            r = db.get(v["id"])
            if r and not r.get("none") and 8 <= v["dur"] <= 180 and v.get("ratio") is not None and (v["ratio"] >= POS or v["ratio"] < NEG):
                rows.append((cid, v, r, 1 if v["ratio"] >= POS else 0))
    rep = {"n": len(rows), "pos": sum(r[3] for r in rows), "neg": sum(1 - r[3] for r in rows), "channels": len({r[0] for r in rows}), "used": False}
    if rep["pos"] < 20 or rep["neg"] < 20 or rep["channels"] < 3:
        rep["why"] = f"Needs at least 20 standout and 20 ordinary shorts with captions from 3 channels (has {rep['pos']} and {rep['neg']} from {rep['channels']})."; _store(rep, None); return rep
    if not semantic.available(): rep["why"] = "The meaning model is not installed yet (Settings, Clipping)."; _store(rep, None); return rep
    if prog: prog("Reading their words")
    X = features([r[2] for r in rows]); y = np.array([r[3] for r in rows]); g = [r[0] for r in rows]
    best = None
    for lam in (1.0, 3.0, 10.0, 30.0):
        res = loco(X, y, g, lam)
        if len(res) >= 3:
            m = float(np.mean(list(res.values())))
            if best is None or m > best[0]: best = (m, lam, res)
    if not best: rep["why"] = "Too few channels have both kinds of shorts to check the model on channels it has not seen."; _store(rep, None); return rep
    m, lam, res = best; rep.update(auc=round(m, 3), lam=lam, per_channel={comp[c]["name"]: round(a, 2) for c, a in res.items()}, tested_channels=len(res))
    beta = ridge(X, y, lam)
    if own:                                                       # your own shorts were never part of the training: the fairest check there is
        ov = [(v, db[v["id"]]) for v in own if v["id"] in db and not db[v["id"]].get("none") and 8 <= v["dur"] <= 180 and v.get("ratio") is not None]
        if len(ov) >= 10:
            sc = predict(beta, features([r for _, r in ov])); rk = lambda a: np.argsort(np.argsort(a)).astype(float)
            rep["own"] = {"n": len(ov), "spearman": round(float(np.corrcoef(rk(sc), rk([v["ratio"] for v, _ in ov]))[0, 1]), 2)}
    rep["used"] = m >= MIN_AUC
    if not rep["used"]: rep["why"] = f"Its accuracy on channels it was not trained on is {m:.2f} (0.50 is a coin flip, it needs {MIN_AUC}). It is not used."
    _store(rep, beta if rep["used"] else None); return rep

def _store(rep, beta):
    MODEL.write_text(json.dumps({"report": rep, "beta": None if beta is None else [float(x) for x in beta], "trained": int(time.time())}), "utf-8"); _mcache["t"] = 0

def model():
    if time.time() - _mcache["t"] > 30:
        try: _mcache["m"] = json.loads(MODEL.read_text("utf-8"))
        except Exception: _mcache["m"] = None
        _mcache["t"] = time.time()
    return _mcache["m"]

def report():
    m = model(); return (m or {}).get("report")

def score(texts, durs=None):
    """Raw scores (higher = more like a standout short) for candidate clips, or None when there is no model that passed its check."""
    m = model()
    if not m or not m.get("beta") or not texts: return None
    try:
        recs = []
        for i, t in enumerate(texts):
            n = len(t.split()); first = re.split(r"(?<=[.!?؟])\s", " ".join(t.split()[:22]))[0]
            recs.append({"t": t, "wps": n / max(5.0, (durs[i] if durs else 40.0)), "hook_words": len(first.split()), "q": bool(re.search(r"[?؟]", first))})
        return predict(np.array(m["beta"]), features(recs))
    except Exception: return None

# ------------------------------------------------------------------ plain-language findings
def openings(comp, n=6):
    db = _load(); out = []
    for cid, d in comp.items():
        for v in d.get("videos", []):
            r = db.get(v["id"])
            hook = re.sub(r"\[[^\]]*\]|♪", " ", r.get("hook") or "").strip()                 # drop [music], [laughter] and note signs
            if r and not r.get("none") and v.get("ratio") and v["ratio"] >= 3.0 and 8 <= v["dur"] <= 180 and len(hook.split()) >= 4:
                out.append({"hook": hook[:140], "channel": d["name"], "ratio": min(round(v["ratio"], 1), 99.9), "id": v["id"]})
    out.sort(key=lambda x: -x["ratio"]); seen, res = {}, []                              # at most 2 per channel so one channel cannot fill the list
    for o in out:
        if seen.get(o["channel"], 0) < 2: res.append(o); seen[o["channel"]] = seen.get(o["channel"], 0) + 1
    return res[:n]

def hook_advice(comp):
    db = _load(); pos, neg = [], []
    for d in comp.values():
        for v in d.get("videos", []):
            r = db.get(v["id"])
            if r and not r.get("none") and 8 <= v["dur"] <= 180 and v.get("ratio") is not None:
                if v["ratio"] >= POS: pos.append(r)
                elif v["ratio"] < NEG: neg.append(r)
    out = []
    if len(pos) < 8 or len(neg) < 8: return out
    for k, label in (("hook_words", "words in the first sentence"), ("wps", "words spoken per second")):
        a, b = statistics.median([r[k] for r in pos]), statistics.median([r[k] for r in neg])
        if b and abs(a - b) / b >= 0.2: out.append(f"Standout shorts have {'more' if a > b else 'fewer'} {label}: median {a:.1f} against {b:.1f} for the rest.")
    qa, qb = sum(r["q"] for r in pos) / len(pos), sum(r["q"] for r in neg) / len(neg)
    if abs(qa - qb) >= 0.12: out.append(f"{qa:.0%} of standout shorts open with a question, against {qb:.0%} of the rest.")
    return out
