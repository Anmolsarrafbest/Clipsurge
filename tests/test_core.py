# Copyright (c) 2026 unlimitedera. All Rights Reserved.
"""Regression tests. Run:  .venv\Scripts\python.exe -m pytest tests -q
Slow detection benchmark guard (needs your finished jobs):  set CLIPSURGE_SLOW=1"""
import json, os, re, subprocess, sys, tempfile
from pathlib import Path
import numpy as np
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("CLIPSURGE_LEARN_DIR", tempfile.mkdtemp(prefix="cs_test_"))
from clipsurge import analyze, learn, render, semantic

def _tr(n=60, seg=6.0, text="so this is a normal sentence about the settings menu"):
    segs = [{"s": i * seg, "e": (i + 1) * seg, "text": text + f" {i}"} for i in range(n)]
    return {"language": "en", "segments": segs, "words": []}

# ---------------------------------------------------------------- detection
def test_find_moments_shape_and_bounds():
    tr = _tr(); dur = 60 * 6; en = np.random.RandomState(1).rand(dur) * 0.1; en[100:110] += 0.8
    out = analyze.find_moments(None, tr, dur, "auto", 5, 15, 40, lambda *_: None, energy=en, opts={"semantic": False})
    assert 1 <= len(out) <= 5
    for m in out:
        assert 0 <= m["start"] < m["end"] <= dur and 10 <= m["end"] - m["start"] <= 45
        assert len(m["feat"]) == len(learn.FEATURES)
    spans = sorted((m["start"], m["end"]) for m in out)
    assert all(b[0] >= a[1] - 0.2 * (a[1] - a[0]) for a, b in zip(spans, spans[1:])), "picks overlap"
    assert [m["score"] for m in out] == sorted((m["score"] for m in out), reverse=True)

def test_loud_moment_is_found():
    tr = _tr(); dur = 360; en = np.full(dur, 0.02); en[200:215] = 0.9
    out = analyze.find_moments(None, tr, dur, "gaming", 3, 15, 40, lambda *_: None, energy=en, opts={"semantic": False})
    assert any(m["start"] < 215 and m["end"] > 200 for m in out)

def test_detection_is_repeatable():
    tr = _tr(); en = np.random.RandomState(2).rand(360)
    a = analyze.find_moments(None, tr, 360, "auto", 5, 15, 40, lambda *_: None, energy=en, opts={"semantic": False})
    b = analyze.find_moments(None, tr, 360, "auto", 5, 15, 40, lambda *_: None, energy=en, opts={"semantic": False})
    assert [(x["start"], x["end"]) for x in a] == [(x["start"], x["end"]) for x in b]

# ---------------------------------------------------------------- meaning
def test_semantic_ranks_story_above_greeting_in_both_languages():
    tx = ["Oh my god you won't believe what just happened, he stole the car and the cops are chasing him",
          "Hey guys welcome back to the channel, don't forget to like and subscribe",
          "ده كان أغرب موقف حصلي في حياتي مكنتش مصدق اللي بيحصل", "اهلا بيكم في قناتنا لا تنسوا الاشتراك"]
    s = semantic.interest(tx)
    assert s[0] > s[1] and s[2] > s[3]

def test_semantic_goal_match_is_cross_language():
    tx = ["I learned that talent matters less than effort and grit", "the weather is nice today and I went shopping",
          "اتعلمت ان المجهود والإصرار أهم من الموهبة", "النهاردة الجو حلو وروحت السوق"]
    g = semantic.goal_match(tx, ["effort beats talent"])
    assert g[0] > g[1] and g[2] > g[3]

# ---------------------------------------------------------------- arabic
def test_arabic_transcript_has_no_latin_letters():
    tr = {"language": "ar", "segments": [], "words": [{"w": "مرحبا", "s": 0, "e": 1}, {"w": "Silva", "s": 1, "e": 2}, {"w": "بايUST", "s": 2, "e": 3}]}
    out = analyze.clean_transcript(tr)
    assert not any(re.search(r"[A-Za-z]", w["w"]) for w in out["words"]) and len(out["words"]) == 3

def test_captions_never_overlap():
    words = [{"w": f"word{i}", "s": i * 0.4, "e": i * 0.4 + 0.45} for i in range(30)]       # words that touch or overlap
    p = Path(tempfile.mkdtemp()) / "c.ass"; render.write_ass(p, words, 0, 12.0, "pop")
    ev = [l for l in p.read_text("utf-8").splitlines() if l.startswith("Dialogue")]
    t = lambda s: sum(float(x) * m for x, m in zip(s.split(":"), (3600, 60, 1)))
    spans = [(t(l.split(",")[1]), t(l.split(",")[2])) for l in ev]
    assert spans and all(b[0] >= a[1] - 0.011 for a, b in zip(spans, spans[1:]))

# ---------------------------------------------------------------- learning
def test_learning_recovers_a_known_taste_and_ignores_noise():
    rng = np.random.RandomState(0); true = np.array([2.0, 0, -1.5] + [0] * (len(learn.FEATURES) - 3))
    X = rng.rand(300, len(true)); y = (rng.rand(300) < 1 / (1 + np.exp(-(X @ true - 0.5)))).astype(float)
    w, b = learn.fit(X, y, np.ones(300))
    assert np.corrcoef(w, true)[0, 1] > 0.9 and learn.auc(X @ w + b, y) > 0.7

def test_shared_data_has_no_private_fields():
    learn.reset(); clip = {"id": 1, "feat": [0.5] * len(learn.FEATURES), "lang": "ar", "mode": "auto"}
    for i in range(30): learn.log_event("secret-project", f"job{i}", dict(clip, id=i), "up" if i % 2 else "delete")
    p, _ = learn.payload(); blob = json.dumps(p)
    assert "secret-project" not in blob and "job1" not in blob and set(p["records"][0]) == {"f", "y", "w", "lang", "mode"}

def test_clips_made_before_the_meaning_signals_still_count():
    learn.reset(); learn.log_event("p", "j", {"id": 1, "feat": [0.1] * 9, "lang": "", "mode": ""}, "up")
    d = learn.dataset(); assert len(d["y"]) == 1 and d["X"].shape[1] == len(learn.FEATURES)

def test_meaning_interest_is_off_by_default_until_proven():
    tr = _tr(); en = np.random.RandomState(4).rand(360)
    a = analyze.find_moments(None, tr, 360, "auto", 5, 15, 40, lambda *_: None, energy=en, opts={"semantic": True})
    b = analyze.find_moments(None, tr, 360, "auto", 5, 15, 40, lambda *_: None, energy=en, opts={"semantic": False})
    assert [(x["start"], x["end"]) for x in a] == [(x["start"], x["end"]) for x in b]

# ---------------------------------------------------------------- community server
def test_community_server_rules(tmp_path, monkeypatch):
    monkeypatch.setenv("COMMUNITY_DATA", str(tmp_path)); monkeypatch.setenv("COMMUNITY_ADMIN", "k")
    from fastapi.testclient import TestClient
    import importlib, community_server.app as srv; importlib.reload(srv); c = TestClient(srv.app)
    own = "a" * 64; f = [0.5] * len(learn.FEATURES)
    ok = c.post("/v1/contribute", json={"schema": learn.SCHEMA, "features": learn.FEATURES, "owner": own, "records": [{"f": f, "y": 1, "w": 2}]})
    assert ok.json()["accepted"] == 1
    bad = c.post("/v1/contribute", json={"schema": learn.SCHEMA, "features": learn.FEATURES, "owner": own, "records": [{"f": [9] * len(f), "y": 1, "w": 2}]})
    assert bad.json()["accepted"] == 0
    assert c.post("/v1/contribute", json={"schema": 1, "features": learn.FEATURES, "owner": own, "records": []}).status_code == 400
    assert c.post("/v1/train").status_code == 403
    assert c.request("DELETE", "/v1/mine", json={"owner": own}).json()["deleted"] == 1

# ---------------------------------------------------------------- app wiring
def test_server_imports_and_has_core_routes():
    import clipsurge.server as s
    paths = {r.path for r in s.app.routes}
    for p in ("/api/jobs", "/api/projects", "/api/settings", "/api/learning", "/api/insights"): assert p in paths

@pytest.mark.parametrize("js", sorted((ROOT / "web").glob("*.js")), ids=lambda p: p.name)
def test_web_scripts_parse(js):
    r = subprocess.run(["node", "--check", str(js)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[:300]

def test_every_source_file_has_the_copyright_header():
    missing = [str(p.relative_to(ROOT)) for p in list((ROOT / "clipsurge").glob("*.py")) + list((ROOT / "community_server").glob("*.py"))
               if p.stat().st_size and "unlimitedera" not in p.read_text("utf-8")[:300]]
    assert not missing, missing

# ---------------------------------------------------------------- detection quality guard (slow)
@pytest.mark.skipif(not os.environ.get("CLIPSURGE_SLOW"), reason="set CLIPSURGE_SLOW=1 (uses your finished jobs)")
def test_meaning_scoring_does_not_hurt_detection():
    out = subprocess.run([sys.executable, str(ROOT / "benchmarks/bench.py"), "--variants", "base,semantic"], capture_output=True, text=True, cwd=ROOT).stdout
    m = re.search(r"AVERAGE\s+([\d.]+)\s+([\d.]+)", out); assert m, out[-400:]
    assert float(m.group(2)) >= float(m.group(1)) - 0.02
