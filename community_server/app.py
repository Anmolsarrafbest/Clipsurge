# Copyright (c) 2026 unlimitedera. All Rights Reserved.
"""Community model server (reference). Receives anonymous clip-score numbers from opted-in Clipsurge
installs, trains one shared model, and serves it back signed.

Run:   python -m community_server.app          (port 8430; set COMMUNITY_ADMIN for /v1/train)
Host:  any machine with a public address (small VPS, home server behind a tunnel). Put HTTPS in front.
Stores only: numeric features, a 0/1 label, a weight, language, mode, and a hashed owner id."""
import base64, json, os, sqlite3, threading, time
from pathlib import Path
import numpy as np
from fastapi import FastAPI, Header, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from clipsurge.learn import FEATURES, SCHEMA, fit, auc

DATA = Path(os.environ.get("COMMUNITY_DATA") or Path(__file__).parent / "data"); DATA.mkdir(parents=True, exist_ok=True)
ADMIN = os.environ.get("COMMUNITY_ADMIN", "")
MIN_OWNERS, MIN_RECORDS, DAILY_LIMIT, OWNER_CAP = 5, 300, 2000, 0.05
db = sqlite3.connect(DATA / "community.db", check_same_thread=False); lock = threading.Lock()
db.execute("create table if not exists rec(id integer primary key, owner text, day integer, f text, y integer, w real, lang text, mode text)")
db.execute("create index if not exists ro on rec(owner)")
db.commit()

KEYF = DATA / "signing.key"
if not KEYF.exists():
    KEYF.write_bytes(Ed25519PrivateKey.generate().private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption()))
KEY = Ed25519PrivateKey.from_private_bytes(KEYF.read_bytes())
PUB = base64.b64encode(KEY.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode()
MODEL = DATA / "model.json"

app = FastAPI(title="Clipsurge community")
_hits = {}   # per-IP request counter (resets every minute): basic abuse limit; real protection is a WAF in front

def _limit(req: Request, per_min=60, name=""):
    ip = (req.headers.get("x-forwarded-for") or (req.client.host if req.client else "?")).split(",")[0].strip()
    k = (ip, name, int(time.time() // 60)); _hits[k] = _hits.get(k, 0) + 1
    if len(_hits) > 5000: _hits.clear()
    if _hits[k] > per_min: raise HTTPException(429, "Too many requests")

@app.get("/healthz")
def healthz(): return {"ok": True}

class Rec(BaseModel):
    f: list[float]; y: int; w: float = 1.0; lang: str = ""; mode: str = ""

class Batch(BaseModel):
    model_config = ConfigDict(populate_by_name=True)
    version: int = Field(0, alias="schema")
    features: list[str]; owner: str; records: list[Rec]

@app.get("/v1/pubkey")
def pubkey(): return {"pubkey": PUB}

@app.get("/v1/stats")
def stats():
    n, o = db.execute("select count(*), count(distinct owner) from rec").fetchone()
    return {"records": n, "contributors": o, "min_records": MIN_RECORDS, "min_contributors": MIN_OWNERS}

@app.post("/v1/contribute")
def contribute(b: Batch, request: Request):
    _limit(request, 20, "contribute")
    if b.version != SCHEMA or b.features != FEATURES: raise HTTPException(400, "Unsupported schema: update Clipsurge")
    if len(b.owner) != 64 or not b.records or len(b.records) > 500: raise HTTPException(400, "Bad batch")
    day = int(time.time() // 86400)
    with lock:
        used = db.execute("select count(*) from rec where owner=? and day=?", (b.owner, day)).fetchone()[0]
        if used + len(b.records) > DAILY_LIMIT: raise HTTPException(429, "Daily limit reached")
        rows = []
        for r in b.records:
            if len(r.f) != len(FEATURES) or any((v < 0 or v > 1) for v in r.f) or r.y not in (0, 1) or not (0.5 <= r.w <= 3): continue
            rows.append((b.owner, day, json.dumps(r.f), r.y, r.w, r.lang[:8], r.mode[:12]))
        db.executemany("insert into rec(owner,day,f,y,w,lang,mode) values(?,?,?,?,?,?,?)", rows); db.commit()
    return {"accepted": len(rows), "rejected": len(b.records) - len(rows)}

class Who(BaseModel):
    owner: str

@app.delete("/v1/mine")
def delete_mine(w: Who, request: Request):
    _limit(request, 10, "mine")
    with lock:
        n = db.execute("delete from rec where owner=?", (w.owner,)).rowcount; db.commit()
    return {"deleted": n}

def _sign(m):
    body = json.dumps(m, sort_keys=True, separators=(",", ":")).encode()
    m["sig"] = base64.b64encode(KEY.sign(body)).decode(); return m

def train():
    rows = db.execute("select owner,f,y,w from rec").fetchall()
    owners = {r[0] for r in rows}
    if len(rows) < MIN_RECORDS or len(owners) < MIN_OWNERS:
        return {"status": "not_ready", "reason": f"Needs {MIN_RECORDS} records from {MIN_OWNERS} people. Have {len(rows)} from {len(owners)}."}
    X = np.array([json.loads(r[1]) for r in rows]); y = np.array([r[2] for r in rows], float); w = np.array([r[3] for r in rows], float)
    own = np.array([r[0] for r in rows]); tot = w.sum()
    for o in owners:                                   # no single person can steer the model
        m = own == o; s = w[m].sum()
        if s > OWNER_CAP * tot: w[m] *= OWNER_CAP * tot / s
    # drop contributors whose labels look random (poisoning / noise): they do not agree with the crowd
    th, b = fit(X, y, w, None, 0.0, 2.0)
    good = []
    for o in owners:
        m = own == o
        a = auc(X[m] @ th + b, y[m]) if m.sum() >= 20 and 0 < y[m].sum() < m.sum() else None
        if a is None or a >= 0.53: good.append(o)
    keep = np.isin(own, good)
    if keep.sum() >= MIN_RECORDS: th, b = fit(X[keep], y[keep], w[keep], None, 0.0, 2.0)
    out = {"version": int(time.time()), "features": FEATURES, "w": [round(float(v), 4) for v in th], "b": round(float(b), 4),
           "n": int(keep.sum()), "contributors": len(good), "auc": auc(X[keep] @ th + b, y[keep]), "trained": time.strftime("%Y-%m-%d")}
    out["auc"] = None if out["auc"] is None else round(out["auc"], 3)
    MODEL.write_text(json.dumps(_sign(out)), "utf-8")
    return {"status": "ok", "n": out["n"], "contributors": out["contributors"], "auc": out["auc"]}

@app.post("/v1/train")
def do_train(x_admin: str = Header("")):
    if not ADMIN or x_admin != ADMIN: raise HTTPException(403, "Admin key required")
    with lock: return train()

@app.get("/v1/model")
def get_model(request: Request):
    _limit(request, 60, "model")
    if not MODEL.exists(): return {"status": "not_ready", "reason": "No community model has been published yet"}
    return json.loads(MODEL.read_text("utf-8"))

def _auto():
    while True:
        time.sleep(3600)
        try:
            with lock: train()
        except Exception: pass

if __name__ == "__main__":
    import uvicorn
    print("Public key (paste into Clipsurge Settings):", PUB)
    threading.Thread(target=_auto, daemon=True).start()
    uvicorn.run(app, host=os.environ.get("HOST", "0.0.0.0"), port=int(os.environ.get("PORT", 8430)), proxy_headers=True, forwarded_allow_ips="*")
