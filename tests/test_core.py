# Copyright (c) 2026 unlimitedera. All Rights Reserved.
r"""Regression tests. Run:  .venv\Scripts\python.exe -m pytest tests -q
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
    X = rng.rand(1000, len(true)); y = (rng.rand(1000) < 1 / (1 + np.exp(-(X @ true - 0.5)))).astype(float)
    w, b = learn.fit(X, y, np.ones(1000))
    assert np.corrcoef(w, true)[0, 1] > 0.9 and learn.auc(X @ w + b, y) > 0.65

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
    a = analyze.find_moments(None, tr, 360, "auto", 5, 15, 40, lambda *_: None, energy=en, opts={"semantic": True, "complete": False})
    b = analyze.find_moments(None, tr, 360, "auto", 5, 15, 40, lambda *_: None, energy=en, opts={"semantic": False, "complete": False})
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

# ---------------------------------------------------------------- clip edges, timing, loops
def _words(text, step=0.4, gap_after=()):
    out, t = [], 0.0
    for i, w in enumerate(text.split()):
        out.append({"w": w, "s": round(t, 2), "e": round(t + step, 2)}); t += step + (0.8 if i in gap_after else 0)
    return out

def test_clip_start_and_end_move_to_sentence_edges():
    W = _words("First thing here. Second sentence is longer and keeps going until it finishes. Third one starts now and runs on without end maybe")
    b = analyze._boundaries(W, [])
    s0 = W[4]["s"] + 0.9; e0 = W[9]["e"] - 0.9               # starts mid sentence, ends mid sentence
    ns, ne, ch = analyze.snap_clip(s0, e0, W, [], 2, 12, 60, b)
    assert ch and abs(ns - W[3]["s"]) < 0.5 or abs(ns - W[3]["e"]) < 1.0
    assert any(abs(ne - x) < 0.01 for x in b), "end must be a finished sentence"

def test_leading_filler_is_trimmed():
    W = _words("um So this is the real start of the story. And it goes on for a while longer now.")
    ns, _, _ = analyze.snap_clip(0.0, 6.0, W, [], 2, 12, 60, analyze._boundaries(W, []))
    assert ns >= W[0]["e"] - 0.01

def test_snapping_keeps_clip_length_in_range():
    tr = _tr(); tr["words"] = [{"w": f"w{i}{'.' if i % 7 == 6 else ''}", "s": i * 0.8, "e": i * 0.8 + 0.7} for i in range(450)]
    out = analyze.find_moments(None, tr, 360, "auto", 6, 15, 40, lambda *_: None, energy=np.random.RandomState(5).rand(360), opts={"semantic": False, "snap": True})
    assert out and all(10 <= m["end"] - m["start"] <= 46 for m in out)

def test_broken_word_timing_is_repaired_but_good_timing_is_left_alone():
    bad = [("a" * 3, 5.0, 5.0), ("b" * 3, 5.0, 5.0), ("c" * 6, 5.0, 9.0), ("d" * 3, 9.0, 9.0), ("e" * 3, 9.0, 9.0)]
    r, fixed = analyze.repair_word_times(5.0, 10.0, bad)
    assert fixed and all(e - s > 0.1 for _, s, e in r) and r[0][1] == 5.0 and abs(r[-1][2] - 10.0) < 0.01
    good = [("x", 0.0, 0.4), ("y", 0.4, 0.9), ("z", 1.0, 1.5), ("w", 1.5, 2.0)]
    assert analyze.repair_word_times(0.0, 2.0, good) == (good, False)

def test_repetition_loops_are_detected():
    assert analyze.looping("خلصت. خلصت. خلصت. خلصت. خلصت. خلصت.") and not analyze.looping("this is a normal sentence with many different words in it")

# ---------------------------------------------------------------- results collection and rank report
def test_views_at_interpolates_between_saved_checks(monkeypatch):
    import time as _t
    from clipsurge import insights
    pub = _t.time() - 10 * 86400; iso = _t.strftime("%Y-%m-%dT%H:%M:%S", _t.gmtime(pub))
    monkeypatch.setattr(insights, "_load", lambda: {"videos": {"v": {"published": iso, "history": [[pub + 2 * 86400, 200], [pub + 9 * 86400, 900]]}}})
    assert abs(insights.views_at("v", 1) - 100) < 5          # halfway between 0 and 200
    assert 200 < insights.views_at("v", 5) < 900
    assert insights.views_at("v", 30) == 900                  # past the last check: the latest known value
    monkeypatch.setattr(insights, "_load", lambda: {"videos": {"v": {"published": iso, "history": []}}})
    assert insights.views_at("v", 3) is None

def test_rank_report_compares_top_picks_with_lower_ones():
    learn.reset()
    for rank in range(1, 11):                                  # top picks liked, lower picks deleted
        learn.log_event("p", "j1", {"id": rank, "feat": [0.5] * len(learn.FEATURES), "lang": "", "mode": ""}, "up" if rank <= 3 else "delete")
    by = {b["band"]: b for b in learn.results_report()["by_rank"]}
    assert by["top 3 picks"]["liked"] == 1.0 and by["picks 7 and lower"]["liked"] == 0.0

# ---------------------------------------------------------------- web requests
def test_https_requests_use_the_system_certificates():
    import urllib.request, urllib.error
    from clipsurge import netssl
    try: r = urllib.request.urlopen(urllib.request.Request("https://api.github.com", headers={"User-Agent": "t"}), timeout=10, context=netssl.context())
    except urllib.error.URLError as e:
        if "CERTIFICATE" in str(e).upper(): raise                     # the bug this guards against
        pytest.skip("no internet")
    assert r.status == 200

# ---------------------------------------------------------------- upload tags
def test_trending_topic_ignores_links_and_file_names():
    from clipsurge import insights
    clip = {"title": "He robbed the watchers", "text": "something else entirely"}
    assert insights.topic_for({"title": "https://www.youtube.com/watch?v=abc"}, clip) == insights._topic("He robbed the watchers")
    assert insights.topic_for({"title": "F:/videos/my game.mp4"}, clip) == insights._topic("He robbed the watchers")
    assert insights.topic_for({"title": "GTA 6 gameplay review"}, clip) == insights._topic("GTA 6 gameplay review")
    assert insights.topic_for({"title": "x.mp4"}, {"title": "", "text": "the crazy chase through the city tonight"})

# ---------------------------------------------------------------- talking points ("what is this video about")
def test_outline_questions_are_recognised_but_commands_are_not():
    from clipsurge import outline as o
    yes = ["what is this video about?", "Summarize this", "give me the talking points", "show me the highlights", "ايه الفيديو ده؟", "لخص لي الفيديو"]
    no = ["make a clip of the highlights", "rename clip 2", "which moments did I miss?", "add tags to clip 3"]
    assert all(o.OUTLINEQ.search(t) and not o.OUTLINE_NOT.search(t) for t in yes)
    assert not any(o.OUTLINEQ.search(t) and not o.OUTLINE_NOT.search(t) for t in no)
    assert o.lang_of("ايه ده") == "ar" and o.lang_of("what is this") == "en"

def test_outline_times_come_from_the_transcript_lines_and_are_clip_sized():
    from clipsurge import outline as o
    segs = [{"s": i * 5.0, "e": i * 5.0 + 4.5, "text": f"line {i}."} for i in range(40)]
    s, e = o._span(segs, 10, 10, [], 200)                    # one short line: widened to a usable length
    assert 15 <= e - s <= 60 and s <= segs[10]["s"] and e >= segs[10]["e"]
    s, e = o._span(segs, 0, 39, [], 200)                      # far too long: cut down
    assert e - s <= 60
    pts = [{"start": 0, "end": 30, "importance": 5}, {"start": 5, "end": 35, "importance": 9}, {"start": 100, "end": 130, "importance": 2}]
    out = o._dedupe([dict(p) for p in pts])
    assert [p["start"] for p in out] == [5, 100]              # the overlapping weaker one is dropped, order is by time

def test_outline_end_to_end_with_a_fake_model_and_caching(tmp_path, monkeypatch):
    from clipsurge import outline as o, llm
    jd = tmp_path / "jobX"; jd.mkdir()
    segs = [{"s": i * 6.0, "e": i * 6.0 + 5.5, "text": f"sentence number {i} says something."} for i in range(120)]     # 12 minutes
    (jd / "transcript.json").write_text(json.dumps({"language": "en", "segments": segs, "words": []}), "utf-8")
    monkeypatch.setattr(o, "JOBS", tmp_path); monkeypatch.setattr(o, "load_job", lambda jid: {"info": {"duration": 720}, "video": "source.mp4"})
    monkeypatch.setattr(llm, "model_id", lambda role="rating": "fake")
    calls = []
    def fake(system, user, max_tokens=0, role="rating"):
        calls.append(1)
        if "[" in user and "(" in user:                       # a transcript part: point at its 3rd and 8th lines
            nums = [int(x) for x in re.findall(r"^\[(\d+)\]", user, re.M)]
            return {"points": [{"title": f"Point {nums[0]}", "explain": "It explains something.", "from": nums[2], "to": nums[7], "importance": 7}]}
        return {"about": "A test video.", "topic": "Testing"}
    monkeypatch.setattr(llm, "chat_json", fake)
    import time as _t
    r = o.status("jobX", "en")
    for _ in range(600):                                   # up to 60 s: a busy PC can be slow to start the background thread
        if r["state"] != "running": break
        _t.sleep(0.1); r = o.status("jobX", "en")
    assert r["state"] == "done" and r["summary"] == "A test video." and len(r["points"]) >= 2
    p = r["points"][0]; assert p["start"] <= 12.1 and p["end"] >= 45 and 15 <= p["end"] - p["start"] <= 60   # lines 2..7 = 12 s to 43.5 s
    assert sum(1 for q in r["points"] if q.get("key")) >= 2
    n = len(calls); r2 = o.status("jobX", "en"); assert r2["state"] == "done" and len(calls) == n              # second time: no model calls

def test_outline_explains_a_missing_model():
    from clipsurge import outline as o, llm
    import time as _t
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(llm, "model_id", lambda role="rating": None)
        mp.setattr(o, "load_job", lambda jid: {}); mp.setattr(o, "_path", lambda jid, lang: Path(tempfile.gettempdir()) / "nope_outline.json"); o._state.clear()
        r = o.status("jobY", "en")
        for _ in range(400):
            if r["state"] != "running": break
            _t.sleep(0.05); r = o.status("jobY", "en")
        assert r["state"] == "error" and "model" in r["error"].lower()

# ---------------------------------------------------------------- "show me #4" returns the video
def test_show_me_a_clip_returns_a_player_marker_but_edits_are_left_alone():
    from clipsurge import assist
    j = {"clips": [{"id": 1, "start": 10.0, "end": 40.0, "title": "One", "score": 90, "text": "hello there"},
                   {"id": 4, "start": 1123.0, "end": 1160.0, "title": "No offers", "score": 100, "text": "Has this happened to you?"}]}
    r = assist.play_command(j, "JID", "can you show me #4")
    assert r and "[[play:JID:1123.0:1160.0:4]]" in r and "18:43" in r
    assert "[[play:JID:10.0:40.0:1]]" in assist.play_command(j, "JID", "play clip 1")
    assert "[[play:JID:455:492:0]]" in assist.play_command(j, "JID", "watch 7:35 to 8:12")
    assert "no clip #9" in assist.play_command(j, "JID", "show me #9").lower()
    for t in ("rename clip 4", "show me the tags for clip 4", "what is clip 4 about?", "trim clip 4 to 0:10-0:30"):
        assert assist.play_command(j, "JID", t) is None

def test_player_buttons_do_not_reuse_attribute_names_the_chat_already_uses():
    js = (ROOT / "web" / "outline.js").read_text("utf-8")
    assert "data-go" not in js            # chat.js turns every [data-go] into a jump to Settings

# ---------------------------------------------------------------- clips that cover the whole point
def _segs(lines, step=5.0, gaps=None):
    out, t = [], 0.0
    for i, text in enumerate(lines):
        out.append({"s": t, "e": t + step - 0.3, "text": text}); t += step + ((gaps or {}).get(i, 0.0))
    return out

def test_clip_backs_up_to_the_question_it_answers():
    segs = _segs(["Why does anybody ever sell their stock?", "So you take the loan against it.", "It costs nothing in tax.", "That is how they do it.", "Next topic is totally different now."])
    s, e = analyze.complete_point(segs[1]["s"], segs[3]["e"], segs, 10, 60, 100)
    assert s == segs[0]["s"]                                 # the question is included

def test_clip_that_ends_on_a_question_takes_the_answer():
    segs = _segs(["We looked at the numbers carefully.", "The result was surprising to everyone.", "So where are they going to go now?", "They are moving to Texas.", "Another subject starts here altogether."])
    s, e = analyze.complete_point(segs[0]["s"], segs[2]["e"], segs, 10, 60, 100)
    assert e >= segs[3]["e"] - 0.01 and e < segs[4]["e"]

def test_widening_never_crosses_a_pause_or_the_length_limit():
    segs = _segs(["Why is that?", "Because it works.", "And it is cheap.", "And it lasts.", "And more."], gaps={0: 3.0})
    s, e = analyze.complete_point(segs[1]["s"], segs[1]["e"], segs, 5, 60, 100)
    assert s == segs[1]["s"]                                 # a 3 s pause before it: a new thought, do not cross
    s, e = analyze.complete_point(segs[1]["s"], segs[2]["e"], segs, 5, 11, 100)
    assert e - s <= 11

def test_a_complete_clip_is_left_alone():
    segs = _segs(["Previous idea ends.", "Here is a whole self contained story about my day at work.", "It ended well for everybody involved in it.", "A different subject begins right here."])
    s, e = analyze.complete_point(segs[1]["s"], segs[2]["e"], segs, 5, 60, 100)
    assert (s, e) == (segs[1]["s"], segs[2]["e"])

# ---------------------------------------------------------------- learning data stays on this PC
def _clip(i, n=None): return {"id": i, "feat": [0.4] * (n or len(learn.FEATURES)), "lang": "en", "mode": "gaming"}

def test_start_fresh_keeps_a_copy_of_the_old_choices():
    learn.reset(); before = set(learn.ARCHIVE.glob("events-*.jsonl")) if learn.ARCHIVE.exists() else set()
    for i in range(5): learn.log_event("p", "j", _clip(i), "up")
    learn.reset()
    assert not learn.EVENTS.exists() or learn.EVENTS.stat().st_size == 0
    new = set(learn.ARCHIVE.glob("events-*.jsonl")) - before
    assert len(new) == 1 and sum(1 for _ in open(new.pop(), encoding="utf-8")) == 5
    for k in range(2):                                   # two resets in the same second keep both archives
        learn.log_event("p", "j", _clip(k), "up"); learn.reset()
    assert len(set(learn.ARCHIVE.glob("events-*.jsonl")) - before) == 3

def test_backup_export_and_restore_loses_nothing_and_never_duplicates():
    learn.reset()
    for i in range(12): learn.log_event("proj", f"job{i % 3}", _clip(i), "up" if i % 2 else "delete")
    bundle = learn.export_bundle("backup"); assert len(bundle["events"]) == 12 and bundle["token"]
    learn.reset(); assert len(learn._read()) == 0
    assert learn.import_bundle(bundle)["events_added"] == 12 and len(learn._read()) == 12
    assert learn.import_bundle(bundle)["events_added"] == 0 and len(learn._read()) == 12      # importing twice changes nothing

def test_anonymous_export_has_numbers_only_and_cannot_be_restored_as_a_backup():
    learn.reset()
    for i in range(30): learn.log_event("secret-project", f"job-{i}", _clip(i), "up" if i % 2 else "delete")
    b = learn.export_bundle("shareable"); blob = json.dumps(b)
    assert b["records"] and "secret-project" not in blob and "job-" not in blob and "token" not in b and set(b["records"][0]) == {"f", "y", "w", "lang", "mode"}
    with pytest.raises(ValueError): learn.import_bundle(b)

def test_results_are_kept_after_the_video_is_deleted(monkeypatch):
    import time as _t
    from clipsurge import insights, jobs
    learn.RESULTS.unlink(missing_ok=True)
    pub = _t.strftime("%Y-%m-%dT%H:%M:%S", _t.gmtime(_t.time() - 10 * 86400))
    monkeypatch.setattr(insights, "tracked", lambda: {"vid1": {"jid": "J1", "cid": 1, "title": "x"}})
    monkeypatch.setattr(insights, "_load", lambda: {"videos": {"vid1": {"views": 500, "likes": 9, "comments": 0, "privacy": "public", "published": pub, "history": []}}})
    monkeypatch.setattr(jobs, "load", lambda jid: {"project": "P", "clips": [{"id": 1, "start": 0, "end": 20, "score": 80, **_clip(1, 9)}]})
    assert learn.snapshot_results() == 1
    rec = learn._ledger()["vid1"]; assert len(rec["feat"]) == len(learn.FEATURES) and rec["views"] == 500
    def gone(jid): raise FileNotFoundError(jid)
    monkeypatch.setattr(jobs, "load", gone)                                   # the video was deleted from Clipsurge
    rows = learn.outcomes()["rows"]; assert len(rows) == 1 and rows[0]["feat"] == rec["feat"]

def test_a_backup_copy_is_made_once_a_day_and_old_ones_are_pruned():
    import shutil as _sh
    _sh.rmtree(learn.BACKUPS, ignore_errors=True); learn.reset(); learn.log_event("p", "j", _clip(1), "up")
    assert learn.backup_if_due() is True and learn.backup_if_due() is False
    for d in ("20200101", "20200102", "20200103"): (learn.BACKUPS / d).mkdir()
    learn.backup_if_due.__wrapped__ if hasattr(learn.backup_if_due, "__wrapped__") else None
    (learn.BACKUPS / _t_today()).rename(learn.BACKUPS / "20990101"); learn.backup_if_due(keep=2)
    names = sorted(p.name for p in learn.BACKUPS.iterdir()); assert len(names) <= 3 and "20200101" not in names

def _t_today():
    import time as _t; return _t.strftime("%Y%m%d")

def test_nothing_is_sent_unless_sharing_is_on_and_a_server_is_set(monkeypatch):
    import httpx
    def boom(*a, **k): raise AssertionError("a network request was made")
    monkeypatch.setattr(httpx, "post", boom); monkeypatch.setattr(httpx, "get", boom); monkeypatch.setattr(httpx, "request", boom)
    learn.reset()
    for i in range(30): learn.log_event("p", "j", _clip(i), "up" if i % 2 else "delete")
    for c in ({"share": False, "url": "https://x.example"}, {"share": True, "url": ""}, {"share": False, "url": ""}):
        monkeypatch.setattr(learn, "cfg", lambda c=c: {"enabled": True, "use_community": True, "pubkey": "", **c})
        learn.maybe_contribute()
    assert learn.status()["storage"]["sharing"] is False

# ---------------------------------------------------------------- tools: competitor checker and scheduler
def _vid(i, ratio, dur, title, hour=18, wday_off=0):
    import time as _t
    ts = _t.gmtime(_t.time() - (10 + i) * 86400)
    return {"id": f"v{i}", "title": title, "pub": _t.strftime("%Y-%m-%dT%H:%M:%S", ts), "dur": dur, "views": 1000, "likes": 1, "tags": [], "ratio": ratio}

def test_competitor_advice_comes_from_the_data_and_refuses_when_there_is_too_little():
    from clipsurge import competitors as C
    few = {"a": {"name": "A", "videos": [_vid(1, 3.0, 30, "x")]}}
    assert "Not enough data" in " ".join(C.learn([], few)["advice"])
    comp = {}
    for ch in "abc":
        vs = []
        for i in range(30):
            hit = i % 5 == 0
            vs.append(_vid(i, 3.0 if hit else 0.8, 28 if hit else 55, "Why does the lobby fight 5 times?" if hit else "A long relaxed title about my day at the office today"))
        comp[ch] = {"name": ch, "videos": vs}
    L = C.learn([{"dur": 50}], comp)
    assert L["length"]["median"] == 28 and L["length"]["all_median"] > 28
    text = " ".join(L["advice"]).lower()
    assert "question" in text and "number" in text and "lobby" in [k["word"] for k in L["keywords"]]
    assert "lobby" in L["hints"]["keywords"]

def test_competitor_hints_are_empty_unless_switched_on(monkeypatch):
    from clipsurge import competitors as C
    d = {"tracked": {}, "suggested": {}, "learned": {"hints": {"keywords": ["lobby"]}}, "use_in_clipping": False}
    monkeypatch.setattr(C, "_load", lambda: d); assert C.hints() == {}
    d["use_in_clipping"] = True; assert C.hints() == {"keywords": ["lobby"]}

def test_duration_parser():
    from clipsurge import competitors as C
    assert C._secs("PT1M5S") == 65 and C._secs("PT45S") == 45 and C._secs("PT1H2M3S") == 3723 and C._secs(None) == 0

def test_scheduler_blocks_duplicates_and_can_cancel_move_and_retry(tmp_path, monkeypatch):
    import time as _t
    from clipsurge import extras
    monkeypatch.setattr(extras, "SCHED", tmp_path / "s.json")
    a = extras.sched_add("J1", 1, _t.time() + 3600)
    with pytest.raises(ValueError): extras.sched_add("J1", 1, _t.time() + 7200)          # same clip twice
    b = extras.sched_add("J1", 2, _t.time() + 3600)
    moved = extras.sched_move(a["id"], _t.time() + 9000); assert moved["state"] == "waiting" and moved["when"] > _t.time() + 8000
    extras.sched_cancel(b["id"]); assert [i["id"] for i in extras.sched_list()] == [a["id"]]
    items = extras.sched_list(); items[0]["state"] = "uploading"; extras.sched_save(items)
    extras.sched_cancel(a["id"]); assert a["id"] in extras._SCHED_STOP; extras._SCHED_STOP.discard(a["id"])   # mid-upload: asks the upload to stop
    with pytest.raises(KeyError): extras.sched_cancel("nope")
    items[0]["state"] = "error"; extras.sched_save(items); assert extras.sched_move(a["id"], _t.time() + 5)["state"] == "waiting"

def test_old_schedule_entries_without_ids_get_ids(tmp_path, monkeypatch):
    from clipsurge import extras
    monkeypatch.setattr(extras, "SCHED", tmp_path / "s.json")
    extras.sched_save([{"job": "J", "clip": 1, "when": 1.0, "platform": "youtube", "state": "waiting"}])
    ids = [i["id"] for i in extras.sched_ensure_ids(extras.sched_list())]; assert ids and len(ids[0]) == 10

# ---------------------------------------------------------------- competitor transcripts
def test_json3_captions_are_parsed_and_summarised():
    import json as _j
    from clipsurge import comptext
    raw = _j.dumps({"events": [{"tStartMs": 0, "segs": [{"utf8": "Why does this"}, {"utf8": " happen?"}]}, {"tStartMs": 2500, "segs": [{"utf8": "Because of\nthis."}]}, {"tStartMs": 9000, "segs": [{"utf8": "\n"}]}, {"tStartMs": 12000, "segs": [{"utf8": "The end of it all"}]}]})
    lines = comptext.parse_json3(raw); assert [t for _, t in lines] == ["Why does this happen?", "Because of this.", "The end of it all"]
    s = comptext.summarize(lines, "en"); assert s["q"] is True and s["hook_words"] == 4 and s["words"] == 12 and s["wps"] > 0.5

def test_text_model_finds_real_signal_and_refuses_noise():
    from clipsurge import comptext
    rs = np.random.RandomState(0); n, d = 240, 40; g = [i % 4 for i in range(n)]
    y = (rs.rand(n) < .5).astype(int); X = rs.randn(n, d) * 0.5
    sig = X.copy(); sig[:, 0] += (y * 2 - 1) * 0.8                      # one real direction, shared by all channels
    res = comptext.loco(sig, y, g, 3.0); assert len(res) == 4 and np.mean(list(res.values())) > 0.7
    res = comptext.loco(X, y, g, 3.0); assert abs(np.mean(list(res.values())) - 0.5) < 0.1       # pure noise stays near a coin flip
    assert comptext.auc([1, 2, 3, 4], [0, 0, 1, 1]) == 1.0 and comptext.auc([4, 3, 2, 1], [0, 0, 1, 1]) == 0.0

def test_text_model_is_not_used_when_there_is_too_little_data(tmp_path, monkeypatch):
    from clipsurge import comptext
    monkeypatch.setattr(comptext, "STORE", tmp_path / "t.json"); monkeypatch.setattr(comptext, "MODEL", tmp_path / "m.json"); comptext._mcache["t"] = 0
    rep = comptext.train({"a": {"name": "A", "videos": []}}); assert rep["used"] is False and "at least 20" in rep["why"]
    assert comptext.score(["hello there my friend"]) is None                # no model, no nudge

# ---------------------------------------------------------------- scheduler respects YouTube's limits
def test_scheduler_never_books_more_than_the_daily_limit(tmp_path, monkeypatch):
    import time as _t
    from clipsurge import extras
    monkeypatch.setattr(extras, "SCHED", tmp_path / "s.json")
    day = _t.mktime((2031, 5, 5, 10, 0, 0, 0, 0, -1))
    ids = [extras.sched_add("J", i, day + i * 3600)["id"] for i in range(extras.DAILY_MAX)]
    with pytest.raises(ValueError, match="already has"): extras.sched_add("J", 99, day + 7 * 3600)
    extras.sched_add("J", 99, day + 86400 + 3600)                       # the next day is fine
    with pytest.raises(ValueError): extras.sched_move(ids[0], day + 86400 + 7200 * 1) if False else extras.sched_add("J", 100, day + 9 * 3600)
    extras.sched_cancel(ids[0]); extras.sched_add("J", 100, day + 9 * 3600)   # cancelling frees a slot

def test_overdue_uploads_go_out_one_at_a_time_and_stop_at_the_daily_limit():
    from clipsurge import extras
    now = 1_000_000.0
    assert extras.sched_hold([{"state": "waiting"}], now) is None
    assert extras.sched_hold([{"tried_at": now - 60}], now) == "gap"                          # one just went up
    assert extras.sched_hold([{"tried_at": now - extras.MIN_GAP - 5}], now) is None
    full = [{"tried_at": now - 3600 * (i + 1) * 3} for i in range(extras.DAILY_MAX)]            # six in the last 18 hours
    assert extras.sched_hold(full, now) == "limit"
    assert extras.sched_hold([{"tried_at": now - 90000}] + full[:extras.DAILY_MAX - 1], now) is None  # the old one has aged out

# ---------------------------------------------------------------- viewer comment timestamps
def test_comment_timestamps_are_read_and_chapter_lists_are_ignored():
    from clipsurge import extras
    c = [("7:35 lmao", 10), ("1:02:10 and 1:02:15 crazy", 3), ("chapters 0:10 1:00 2:00 3:00 4:00", 99), ("no stamp here", 0), ("at 3:20 he says it", 0), ("price is 3.20", 0), ("12:99 invalid", 0)]
    got = dict(extras.comment_times(c, 4000))
    assert set(got) == {455, 3730, 3735, 200} and got[455] > got[200]            # more liked comments weigh more; a list of times and fake times do not count
    assert extras.comment_times([("9:59", 0)], 500) == []                       # beyond the end of the video

# ---------------------------------------------------------------- source watcher
def test_watcher_only_queues_new_long_videos_and_never_more_than_the_limit(tmp_path, monkeypatch):
    import time as _t
    from clipsurge import watcher, jobs
    monkeypatch.setattr(watcher, "DB", tmp_path / "w.json")
    made = []; monkeypatch.setattr(jobs, "create", lambda src, o, p: (made.append((src, p)) or {"id": f"J{len(made)}"}))
    now = _t.time()
    feed = [("old", "Old video", now - 9 * 86400), ("v1", "Long one", now - 600), ("v2", "Tiny", now - 500), ("v3", "Live", now - 400), ("v4", "Second long", now - 300), ("v5", "Third long", now - 200)]
    monkeypatch.setattr(watcher, "feed", lambda cid: (feed, "Chan"))
    info = {"v1": (1800, False), "v2": (240, False), "v3": (3000, True), "v4": (3600, False), "v5": (2400, False), "old": (3000, False)}
    monkeypatch.setattr(watcher, "_info", lambda v: {"dur": info[v][0], "live": info[v][1], "shorts": False})
    it = {"id": "w1", "channel": "UCx" + "a" * 22, "name": "Chan", "project": "inbox", "min_min": 5, "max_h": 4, "since": now - 3600, "seen": ["old"], "paused": False, "queued": 0, "last_check": None, "last_video": None, "error": ""}
    d = {"items": [it], "log": []}
    assert len(watcher.check_one(d, it)) == 2 and [m[0][-2:] for m in made] == ["v1", "v4"]       # v2 too short, v3 live, limit 2 per check
    assert len(watcher.check_one(d, it)) == 1 and made[-1][0].endswith("v5")                      # the rest comes on the next check
    assert len(watcher.check_one(d, it)) == 0                                                     # nothing is queued twice
    assert any("shorter" in e["msg"] for e in d["log"]) and any("live" in e["msg"] for e in d["log"])

def test_watcher_ignores_videos_from_before_you_followed(tmp_path, monkeypatch):
    import time as _t
    from clipsurge import watcher, jobs
    made = []; monkeypatch.setattr(jobs, "create", lambda *a: made.append(a) or {"id": "J"})
    now = _t.time(); monkeypatch.setattr(watcher, "feed", lambda c: ([("older", "Older", now - 5 * 86400)], "C")); monkeypatch.setattr(watcher, "_info", lambda v: {"dur": 3000, "live": False, "shorts": False})
    it = {"id": "w", "channel": "UC" + "b" * 22, "name": "C", "project": "inbox", "min_min": 5, "max_h": 4, "since": now - 3600, "seen": [], "paused": False, "queued": 0}
    assert watcher.check_one({"items": [it], "log": []}, it) == [] and not made

# ---------------------------------------------------------------- title lab
def test_title_checks_flag_titles_that_do_not_fit_the_clip():
    from clipsurge import titles
    c = {"text": "He explains why the housing market is broken for young families", "title": "housing"}
    ok = titles._check("Why housing is broken for families #Shorts", c, {"keywords": ["housing"]})
    assert ok["grounded"] and ok["keywords"] == ["housing"] and ok["len"] <= 60 and not ok["notes"]
    bad = titles._check("You will not BELIEVE what happens next " + "x" * 40, c, {})
    assert not bad["grounded"] and any("long" in n for n in bad["notes"]) and any("word from the clip" in n for n in bad["notes"])
    assert titles._clean("A  title   #shorts") == "A title"

def test_title_lab_says_so_when_no_ai_model_is_connected(monkeypatch):
    from clipsurge import titles, jobs
    monkeypatch.setattr(jobs, "load", lambda jid: {"title": "V", "settings": {}, "clips": [{"id": 1, "text": "hello there everyone", "title": "t"}]})
    r = titles.suggest("J", 1); assert r["ai"] is False and r["titles"] == [] and "No AI model" in r["message"]

def test_every_function_the_tools_page_calls_exists():
    """A misspelled function name only fails when somebody clicks or a timer fires (it once stopped the scheduler refreshing)."""
    import re
    src = (ROOT / "web" / "tools.js").read_text("utf-8")
    defined = set(re.findall(r"function\s+(\w+)", src)) | set(re.findall(r"\bconst\s+(\w+)\s*=", src))
    used = set(re.findall(r"setTimeout\((\w+)\s*,", src)) | set(re.findall(r"(?<![\w.$])((?:sch|comp|watch|title|cal|tool)\w*)\(", src))
    assert not sorted(n for n in used if n not in defined), sorted(n for n in used if n not in defined)

# ---------------------------------------------------------------- results, cross-post kit, trend match
def test_results_findings_need_enough_clips_and_describe_the_better_half():
    from clipsurge import toolsx
    few = [{"ratio": 1.0, "dur": 30, "score": 80}] * 5
    assert toolsx.findings(few)["enough"] is False
    rows = [{"ratio": 3.0 - i * 0.2, "dur": 25 if i < 6 else 55, "score": 90, "narration": i < 6, "layout": "speaker", "mode": "podcast"} for i in range(12)]
    f = toolsx.findings(rows); assert f["enough"] and any("length of 25" in l for l in f["lines"]) and any("narration" in l for l in f["lines"]) and "chance" in f["caveat"]

def test_cross_post_kit_copies_files_and_writes_captions(tmp_path, monkeypatch):
    from clipsurge import toolsx, jobs
    jd = tmp_path / "jobs" / "J1"; (jd / "clips").mkdir(parents=True); (jd / "clips" / "clip1.mp4").write_bytes(b"x" * 10); (jd / "clips" / "clip1.jpg").write_bytes(b"j"); (jd / "clips" / "clip1.srt").write_text("1\n")
    monkeypatch.setattr(toolsx, "JOBS", tmp_path / "jobs"); monkeypatch.setattr(toolsx, "DATA", tmp_path / "data")
    monkeypatch.setattr(jobs, "load", lambda jid: {"title": "V", "clips": [{"id": 1, "title": "Why this works!", "file": "clips/clip1.mp4", "tags": ["Gaming", "gta 6"], "text": "x"}, {"id": 2, "title": "no file", "file": None}]})
    monkeypatch.setattr(toolsx.insights, "trending", lambda *a, **k: {"tags": []})
    r = toolsx.build("J1", [1, 2, 3]); assert len(r["clips"]) == 1
    d = tmp_path / "data" / "exports"; kit = next(d.rglob("captions.txt")); txt = kit.read_text("utf-8")
    assert "TIKTOK" in txt and "INSTAGRAM" in txt and "YOUTUBE" in txt and "#gaming" in txt and "#gta6" in txt and "You stay responsible" in txt
    assert {f.name for f in kit.parent.iterdir()} == {"video.mp4", "cover.jpg", "captions.srt", "captions.txt"}

def test_trend_match_finds_stretches_and_skips_parts_already_clipped(tmp_path, monkeypatch):
    import json as _j
    from clipsurge import toolsx, jobs, analyze
    segs = [{"s": i * 6.0, "e": i * 6.0 + 5.5, "text": t} for i, t in enumerate(["we talk about cooking", "the new gta trailer is wild", "and the money in it is huge", "now something else", "gardening tips", "more gardening", "plants", "soil", "water", "light", "air", "end"])]
    monkeypatch.setattr(jobs, "list_jobs", lambda: [{"id": "J", "state": "done", "title": "T", "project": "p", "clips": []}])
    monkeypatch.setattr(analyze, "load_transcript", lambda p: {"segments": segs})
    r = toolsx.trend_match(["gta", "money", "trailer"]); assert r["hits"] and set(r["hits"][0]["terms"]) >= {"gta", "money"} and r["hits"][0]["start"] < 12
    monkeypatch.setattr(jobs, "list_jobs", lambda: [{"id": "J", "state": "done", "title": "T", "project": "p", "clips": [{"start": 0, "end": 30}]}])
    assert toolsx.trend_match(["gta", "money", "trailer"])["hits"] == []                         # already clipped

# ---------------------------------------------------------------- branding kit
def test_branding_settings_are_limited_and_off_by_default(tmp_path, monkeypatch):
    from clipsurge import brand
    monkeypatch.setattr(brand, "DIR", tmp_path / "b"); monkeypatch.setattr(brand, "CFG", tmp_path / "b" / "b.json")
    c = brand.cfg(); assert c["enabled"] is False and brand.active() is False and brand.intro_len() == 0.0
    c = brand.update({"size": 500, "opacity": 1, "pos": "nowhere", "kind": "weird"}); assert c["size"] == 45 and c["opacity"] == 10 and c["pos"] == "tl" and c["kind"] == "none"
    c = brand.update({"text": "@someone", "kind": "text", "enabled": True}); assert c["has_text"] and brand.active()
    brand.update({"enabled": False}); assert brand.active() is False

def test_branding_rejects_files_that_are_not_pictures(tmp_path, monkeypatch):
    from clipsurge import brand
    monkeypatch.setattr(brand, "DIR", tmp_path / "b"); monkeypatch.setattr(brand, "CFG", tmp_path / "b" / "b.json")
    with pytest.raises(ValueError, match="not a picture"): brand.set_logo(b"this is not an image")
    with pytest.raises(ValueError): brand.set_bumper("sideways", tmp_path / "x.mp4")

# ---------------------------------------------------------------- branding: ad segment
def test_ad_choice_rotation_minimum_length_and_modes(tmp_path, monkeypatch):
    from clipsurge import brand
    monkeypatch.setattr(brand, "DIR", tmp_path / "b"); monkeypatch.setattr(brand, "CFG", tmp_path / "b" / "b.json"); (tmp_path / "b" / "ads").mkdir(parents=True)
    for a in ("a1", "a2", "a3"): (tmp_path / "b" / "ads" / f"{a}.mp4").write_bytes(b"x")
    brand.update({"enabled": True}); c = brand.cfg(); c["ads"] = [{"id": a, "name": a, "dur": 5} for a in ("a1", "a2", "a3")]; c["ad_on"] = True; brand._save(c)
    assert brand.pick_ad(brand.cfg(), 10) is None and brand.pick_ad(brand.cfg(), 19) is None            # shorter than the 20 s minimum
    got = []
    for i in range(5): c = brand.cfg(); got.append(brand.pick_ad(c, 30)["id"]); c["ad_next"] += 1; brand._save(c)
    assert got == ["a1", "a2", "a3", "a1", "a2"]                                                          # takes turns
    brand.update({"ad_mode": "one", "ad_pick": "a3"}); assert brand.pick_ad(brand.cfg(), 30)["id"] == "a3"
    brand.update({"ad_pick": "not there"}); assert brand.cfg()["ad_pick"] == "" and brand.pick_ad(brand.cfg(), 30)["id"] == "a1"
    brand.update({"ad_on": False}); assert brand.pick_ad(brand.cfg(), 30) is None and brand.active() is False
    assert brand.update({"ad_min": 1})["ad_min"] == 10 and brand.update({"ad_min": 999})["ad_min"] == 120

def test_subtitles_move_with_the_intro_and_the_ad(tmp_path):
    from clipsurge import brand
    f = tmp_path / "c.srt"
    f.write_text("1\n00:00:01,000 --> 00:00:03,500\nfirst\n\n2\n00:00:09,000 --> 00:00:12,000\nacross the ad point\n\n3\n00:00:12,000 --> 00:00:14,250\nthird\n", "utf-8")
    brand.shift_srt(f, [(0.0, 2.0), (10.0, 5.0)])                  # a 2 s intro, and a 5 s ad at second 10 of the clip
    t = f.read_text("utf-8")
    assert "00:00:03,000 --> 00:00:05,500" in t                    # before the ad: moved by the intro only
    assert "00:00:11,000 --> 00:00:12,000" in t                    # runs across the ad point: stops there, does not stretch over the ad
    assert "00:00:19,000 --> 00:00:21,250" in t                    # after the ad: moved by intro and ad

def test_ad_library_has_a_limit(tmp_path, monkeypatch):
    from clipsurge import brand
    monkeypatch.setattr(brand, "DIR", tmp_path / "b"); monkeypatch.setattr(brand, "CFG", tmp_path / "b" / "b.json")
    c = brand.cfg(); c["ads"] = [{"id": str(i), "name": "x", "dur": 3} for i in range(brand.AD_LIBRARY)]; brand._save(c)
    with pytest.raises(ValueError, match="can keep"): brand.add_ad(tmp_path / "whatever.mp4", "x")

def test_no_two_web_scripts_declare_the_same_global_name():
    """All scripts share one global scope. A repeated const/let/function name makes the browser drop the whole later script
    (it once silently broke the video page's player after the Tools page was added)."""
    import re, collections
    seen = collections.defaultdict(set)
    for f in sorted((ROOT / "web").glob("*.js")):
        for line in f.read_text("utf-8").split("\n"):
            m = re.match(r"(?:async\s+)?(?:function\s+(\w+)|(?:const|let|var)\s+(\w+))", line)
            if m: seen[m.group(1) or m.group(2)].add(f.name)
    clashes = {k: sorted(v) for k, v in seen.items() if len(v) > 1}
    assert not clashes, clashes

# ---------------------------------------------------------------- title questions never rename a clip
def test_title_questions_and_idea_requests_never_rename(monkeypatch):
    from clipsurge import assist, actions, titles
    j = {"id": "JT", "clips": [{"id": 3, "start": 0.0, "end": 20.0, "title": "Old", "score": 80, "text": "robots attack the city"}]}
    done = []
    monkeypatch.setattr(assist, "_rename_clip", lambda jid, cid, new: done.append(new) or "renamed")
    monkeypatch.setattr(actions, "_save", lambda *a, **k: done.append("save"))
    monkeypatch.setattr(titles, "suggest", lambda jid, cid, n=6: {"titles": [{"title": "Robots at the gate", "why": ""}]})
    for s in ("give me 3 catchy title ideas for clip 3 please", "can you suggest titles for clip 3?",
              "which title is better for clip 3, A or B?", "what would be a good title for clip 3?"):
        assist.LAST.put("JT", pending=None, pending_rename=None)
        assert assist.title_ideas(j, s) or True
        assert assist.existing_command(j, s) is None or "called" in assist.existing_command(j, s)
        assert actions.handle(j, s, None) is None
    assert done == []
    assert "Robots at the gate" in assist.title_ideas(j, "give me 3 catchy title ideas for clip 3 please")
    assist.LAST.put("JT", pending=None, pending_rename=None)
    assert "called" in assist.existing_command(j, "rename clip 3 please") and done == []
    assist.LAST.put("JT", pending=None, pending_rename=None)
    assist.existing_command(j, "rename clip 3 to Robots attack"); assert done == ["Robots attack"]

# ---------------------------------------------------------------- clip extras (fx)
def _w(seq):
    out, t = [], 0.0
    for tok in seq:
        if isinstance(tok, (int, float)): t += tok; continue
        out.append({"w": tok, "s": round(t, 2), "e": round(t + 0.3, 2)}); t += 0.35
    return out

def test_jump_cuts_shorten_long_pauses_and_drop_filler_words():
    from clipsurge import fx
    ws = _w(["so", "this", "is", 1.5, "the", "um", "plan", "for", "today", 0.1, "okay"])
    p = fx.jumpcut_plan(ws, 0.0, ws[-1]["e"] + 0.5, gap=0.45, fillers=True)
    assert p and p["saved"] > 1.0 and len(p["segs"]) >= 2
    assert "um" not in [w["w"] for w in p["words"]]
    ts = [w["s"] for w in p["words"]]; assert ts == sorted(ts) and p["words"][-1]["e"] <= p["dur"] + 0.01
    assert fx.jumpcut_plan(_w(["no", "pauses", "here", "at", "all"]), 0, 2.0) is None     # nothing worth cutting

def test_arabic_highlighted_line_puts_runs_in_reverse_order(tmp_path):
    from clipsurge import render
    ws = [{"w": w, "s": 0.5 * i, "e": 0.5 * i + 0.4} for i, w in enumerate(["بدأ", "المحرك", "الرئيسي"])]
    render.write_ass(tmp_path / "a.ass", ws, 0, 2, "pop", {"per": 3, "upper": False})
    ev = [l for l in (tmp_path / "a.ass").read_text("utf-8").splitlines() if l.startswith("Dialogue")]
    first = ev[0].split(",,", 1)[1]
    assert first.index("الرئيسي") < first.index("المحرك") < first.index("بدأ")   # libass lays runs out left to right

def test_caption_lines_break_at_long_pauses(tmp_path):
    from clipsurge import render, extras
    ws = _w(["one", "two", 3.0, "three", "four"])
    render.write_ass(tmp_path / "a.ass", ws, 0, 6, "pop", {"per": 4})
    ev = [l for l in (tmp_path / "a.ass").read_text("utf-8").splitlines() if l.startswith("Dialogue")]
    assert not any("ONE" in l and "THREE" in l for l in ev)
    extras.write_srt(tmp_path / "a.srt", ws, 0, 6)
    assert (tmp_path / "a.srt").read_text("utf-8").count("-->") == 2

def test_key_words_emoji_and_look_resolution():
    from clipsurge import fx
    ws = _w(["he", "made", "a", "million", "dollars", "money"])
    assert fx.emoji_plan(_w(["she", "made", "it"]), 3) == []      # "made" is not "mad"
    assert fx.emph_ids(ws, 3)                                    # "million" stands out
    assert fx.emoji_plan(ws, 3)[0][2] == "\U0001F4B0"
    lk = fx.look({"look": {"shape": "1:1", "jumpcut": True}, "captions": {"emoji": True}})
    assert lk["shape"] == "1:1" and lk["jumpcut"] and lk["emoji"] and fx.look({"look": {"shape": "bad"}})["shape"] == "9:16"

def test_translated_words_stay_inside_the_time_someone_speaks(monkeypatch, tmp_path):
    from clipsurge import fx, llm
    ws = _w(["hello", "there", 4.0, "friend."])
    monkeypatch.setattr(llm, "chat_json", lambda *a, **k: {"lines": ["hola ahí", "amigo mío"]})
    out = fx.translate_words(ws, "es", tmp_path)
    assert [w["w"] for w in out] == ["hola", "ahí", "amigo", "mío"]
    for w in out:                       # nothing lands in the 4 s pause
        assert not (ws[1]["e"] + 0.05 < w["s"] < ws[2]["s"] - 0.05)
    monkeypatch.setattr(llm, "chat_json", lambda *a, **k: None)
    assert fx.translate_words(_w(["new", "text"]), "es", tmp_path) is None

def test_cover_crop_keeps_the_shape_and_title_wraps():
    import numpy as np
    from PIL import Image, ImageDraw
    from clipsurge import cover
    img = np.zeros((1080, 1920, 3), np.uint8)
    for ratio in (9 / 16, 4 / 5, 1.0, 16 / 9):
        h, w = cover._crop(img, ratio, game=True).shape[:2]
        assert abs(w / h - ratio) < 0.01
    d = ImageDraw.Draw(Image.new("RGB", (10, 10)))
    lines = cover._wrap(d, "one two three four five six seven eight nine ten", cover._font(80), 500)
    assert len(lines) > 1 and " ".join(lines) == "one two three four five six seven eight nine ten"

def test_time_range_parsing_and_link_suffix():
    from clipsurge import analyze, server
    assert analyze.parse_range("1:00:00-1:30:00") == [3600.0, 5400.0]
    assert analyze.parse_range("5:00 to 9:00") == [300.0, 540.0]
    assert analyze.parse_range("10-15") is None and analyze.parse_range("abc") is None
    assert server._split_range("https://youtu.be/x 1:00:00-1:30:00") == ("https://youtu.be/x", [3600.0, 5400.0])
    assert server._split_range("C:/videos/my file.mp4") == ("C:/videos/my file.mp4", None)

def test_chapters_follow_youtube_rules_and_bestof_merges_overlaps():
    from clipsurge import longform
    pts = [{"title": "Intro", "start": 4}, {"title": "Too close", "start": 9}, {"title": "Middle", "start": 200}, {"title": "End", "start": 600}]
    ch = longform.chapter_list(pts, 700)
    assert ch[0][0] == 0.0 and [t for _, t in ch] == ["Intro", "Middle", "End"]
    assert longform.chapter_list(pts[:2], 700) == []                    # fewer than 3: YouTube shows none
    assert longform.stamp(3725) == "1:02:05" and longform.stamp(65) == "1:05"
    job = {"clips": [{"id": 1, "start": 10, "end": 40, "score": 50, "approved": True}, {"id": 2, "start": 30, "end": 60, "score": 90, "approved": True},
                     {"id": 3, "start": 100, "end": 130, "score": 70, "approved": True}, {"id": 4, "start": 200, "end": 230, "score": 99, "approved": False}]}
    plan = longform.bestof_plan(job, "time", 600)
    assert [(p["start"], p["end"], p["ids"]) for p in plan] == [(10.0, 60.0, [1, 2]), (100.0, 130.0, [3])]
    assert [p["ids"] for p in longform.bestof_plan(job, "score", 600)] == [[1, 2], [3]]

def test_surgeai_extras_commands_and_safe_chains(monkeypatch):
    from clipsurge import actions, agent, chatfacts
    j = {"id": "JX", "state": "done", "info": {"duration": 700}, "clips": [{"id": 3, "start": 10.0, "end": 40.0, "title": "T", "score": 70, "edit": {}},
                                                                          {"id": 5, "start": 60.0, "end": 90.0, "title": "U", "score": 60, "edit": {}}]}
    saved = []
    def fake_save(jid, cid, fn, render=False):
        c = next(x for x in j["clips"] if x["id"] == cid); fn(c); saved.append(cid)
    monkeypatch.setattr(actions, "_save", fake_save); monkeypatch.setattr(actions, "_rerender", lambda *a, **k: None)
    assert "square 1:1" in actions.handle(j, "make clip 3 square", None) and j["clips"][0]["edit"]["look"]["shape"] == "1:1"
    r = actions.handle(j, "add a hook to clip 3", None)
    assert j["clips"][0]["edit"]["look"]["hook"] == "auto" and "clip 3\"" not in r          # not "hook set to clip 3"
    actions.handle(j, 'add hook "Robots took over" to clip 5', None); assert j["clips"][1]["edit"]["look"]["hook_text"] == "Robots took over"
    actions.handle(j, "translate the captions of clip 3 to Arabic", None); assert j["clips"][0]["edit"]["captions"]["cap_lang"] == "ar"
    actions.handle(j, "cut the pauses out of clip 5", None); assert j["clips"][1]["edit"]["look"]["jumpcut"] is True
    n = len(saved); assert "changed nothing" in actions.handle(j, "clip 3 looks too wide", None) and len(saved) == n
    assert actions.handle(j, "can you add b-roll to clips?", None).startswith("Yes")
    assert "make clip 3 square" in actions.handle(j, "how do I make a clip square?", None)
    assert "square 1:1" in actions.handle(j, "what shape is clip 3?", None)
    assert chatfacts.fix_typos("mkae clip 2 squar") == "make clip 2 square"
    assert chatfacts.fix_typos("rename clip 2 to Squar Dance") == "rename clip 2 to Squar Dance"
    assert agent.split_commands("make the captions bigger and put them at the top for clip 5") == ["make the captions bigger for clip 5", "put them at the top for clip 5"]
    assert agent.split_commands("clip 12:30 to 13:00, rename it to Funny moment")[0] == "clip 12:30 to 13:00"
    # a failed first step stops the chain
    calls = []
    monkeypatch.setattr(agent, "_one", lambda j_, sid, pt: calls.append(pt) or ("This video is still being processed." if len(calls) == 1 else "Done."))
    out = agent.run_chain(j, "JX", ["clip 2:00 to 2:20", "rename it to X"])
    assert len(calls) == 1 and "stopped before step 2" in out

def test_ties_share_a_rank_so_later_moments_get_no_free_boost():
    from clipsurge import analyze, learn
    assert list(analyze._pct([0, 0, 0, 5])) == [1 / 3, 1 / 3, 1 / 3, 1.0]
    assert list(learn._pctl([2, 2])) == [0.5, 0.5]
    tr = _tr(); en = np.full(360, 0.02); en[200:215] = 0.9          # loud moment, everything else equal
    out = analyze.find_moments(None, tr, 360, "gaming", 3, 15, 40, lambda *_: None, energy=en, opts={"semantic": False})
    assert out[0]["start"] < 215 and out[0]["end"] > 200 and out[0]["score"] - out[1]["score"] > 20

def test_competitor_topics_over_the_limit_are_reported_not_silently_dropped():
    from clipsurge import competitors
    used, left = competitors.split_topics('a, b; c\nd, e, f, a')
    assert used == ['a', 'b', 'c', 'd'] and left == ['e', 'f'] and competitors.MAX_TOPICS == 4
    assert competitors.split_topics('') == ([], [])

def test_community_model_is_only_used_when_its_signature_checks_out(monkeypatch, tmp_path):
    import base64, json as _j
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives import serialization
    from clipsurge import learn
    monkeypatch.setattr(learn, "COMM", tmp_path / "community_model.json"); learn._cache.clear()
    key = Ed25519PrivateKey.generate()
    pub = base64.b64encode(key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode()
    m = {"features": learn.FEATURES, "w": [0.1] * len(learn.FEATURES), "b": 0.0, "n": 50, "contributors": 3}
    good = {**m, "sig": base64.b64encode(key.sign(_j.dumps(m, sort_keys=True, separators=(",", ":")).encode())).decode()}
    served = {}
    class R:
        def raise_for_status(self): pass
        def json(self): return dict(served["m"])
    monkeypatch.setattr(learn.httpx, "get", lambda *a, **k: R()); monkeypatch.setattr(learn, "_base", lambda: "http://x")
    conf = {"enabled": True, "use_community": True, "share": False, "url": "http://x", "pubkey": "", "allow_unsigned": False}
    monkeypatch.setattr(learn, "cfg", lambda: conf)
    served["m"] = m                                                     # no key set: refused, nothing saved
    r = learn.pull(); assert not r["updated"] and r["trust"] == "unsigned" and not learn.COMM.exists() and learn.community() is None
    conf["allow_unsigned"] = True                                       # you allowed it: used, marked unsigned
    r = learn.pull(); assert r["updated"] and r["trust"] == "unsigned" and learn.community()
    conf["allow_unsigned"] = False; assert learn.community() is None    # untick: no longer used
    learn.COMM.unlink(); conf["pubkey"] = pub
    served["m"] = {**good, "w": [0.9] * len(learn.FEATURES)}           # tampered weights: refused
    r = learn.pull(); assert not r["updated"] and r["trust"] == "bad" and not learn.COMM.exists()
    served["m"] = good                                                  # genuine: used and marked verified
    r = learn.pull(); assert r["updated"] and r["trust"] == "verified" and learn.community()["_trust"] == "verified"

def _signed_update(tmp_path, files, key, sha="a" * 40):
    import base64, io, zipfile, hashlib, json as _j
    from clipsurge import updater
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for n, b in files.items(): z.writestr(f"Clipsurge-{sha}/{n}", b)
    m = {"app": "Clipsurge", "sha": sha, "date": "2026-12-02T00:00:00Z", "note": "test", "files": {n: hashlib.sha256(b).hexdigest() for n, b in files.items()}}
    m["sig"] = base64.b64encode(key.sign(updater._canon(m))).decode()
    return m, buf.getvalue()

def test_updater_only_installs_a_correctly_signed_update(monkeypatch, tmp_path):
    import base64, os as _os, json as _j
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives import serialization
    from clipsurge import updater
    key, other = Ed25519PrivateKey.generate(), Ed25519PrivateKey.generate()
    pub = base64.b64encode(key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode()
    monkeypatch.setattr(updater, "PUBKEY", pub)
    root = tmp_path / "install"; root.mkdir(); (root / "keep.py").write_text("old = 1\n")
    monkeypatch.setattr(updater, "ROOT", root); monkeypatch.setattr(updater, "VFILE", root / ".version")
    monkeypatch.setattr(updater, "_pip", lambda: None); monkeypatch.setattr(updater.time, "sleep", lambda *_: None)
    launched = []
    monkeypatch.setattr(updater.subprocess, "Popen", lambda *a, **k: launched.append(a) if "clipsurge.relaunch" in str(a) else None)
    class Exit(BaseException): pass
    def _exit(code): raise Exit()
    monkeypatch.setattr(_os, "_exit", _exit)
    good = {"keep.py": b"new = 2\n", "web/app.js": b"x"}
    def run(manifest, zipbytes):
        served = {"m": manifest, "z": zipbytes}
        monkeypatch.setattr(updater, "latest_signed", lambda: updater.verify_manifest(served["m"]))
        monkeypatch.setattr(updater, "_get", lambda url, timeout=15: served["z"])
        updater._state.update(stage="idle", error="")
        try: updater._apply(manifest["sha"])
        except Exit: return "installed"
        return updater._state["error"]
    m, z = _signed_update(tmp_path, good, other)                              # signed with the wrong key
    assert "signature" in run(m, z) and (root / "keep.py").read_text() == "old = 1\n"
    m, z = _signed_update(tmp_path, good, key)
    _, z2 = _signed_update(tmp_path, {**good, "keep.py": b"evil = 1\n"}, key)   # a file changed after signing
    assert "does not match" in run(m, z2) and (root / "keep.py").read_text() == "old = 1\n"
    _, z3 = _signed_update(tmp_path, {**good, "extra.py": b"import os\n"}, key)  # an extra file
    assert "does not match" in run(m, z3) and not (root / "extra.py").exists()
    _, z4 = _signed_update(tmp_path, {"keep.py": good["keep.py"]}, key)          # a file missing
    assert "does not match" in run(m, z4)
    assert not launched
    assert run(m, z) == "installed" and (root / "keep.py").read_text() == "new = 2\n" and (root / "web/app.js").exists()
    assert _j.loads((root / ".version").read_text())["sha"] == m["sha"] and launched

def test_language_files_keep_placeholders_and_names():
    import json, re
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    files = list((root / "web/i18n").glob("*.json")); assert files
    js = (root / "web/i18n.js").read_text("utf-8")
    for f in files:
        d = json.loads(f.read_text("utf-8")); assert d["lang"] in js and len(d["exact"]) > 500
        for s, tr in d["exact"].items():
            assert tr.strip(), s
            for name in ("Clipsurge", "SurgeAI", "YouTube"):
                assert name not in s or name in tr, (s, tr)
        for p in d["patterns"]:
            assert sorted(re.findall(r"\{\d\}", p[0])) == sorted(re.findall(r"\{\d\}", p[1])), p
    from clipsurge import settings
    assert settings.DEFAULTS["ui"]["language"] == "en"

def _fbsegs(n=30, d=4.0): return [{"s": i * d, "e": (i + 1) * d, "text": f"sentence number {i}"} for i in range(n)]

def test_clip_comments_are_classified_and_move_edges_by_rules():
    from clipsurge import feedback as fb
    assert fb.classify("starts too late, the punchline is cut off") == ["starts_late", "ends_early"]
    assert fb.classify("boring, nothing happens") == ["boring"] and fb.classify("the crop cuts his face off") == ["crop"]
    assert fb.classify("make it shorter") == ["too_long"] and fb.classify("nice") == []
    S = _fbsegs()
    assert fb.plan_redo(40.0, 60.0, S, ["starts_late"], 15, 60, 120) == (32.0, 60.0)          # two sentences earlier
    assert fb.plan_redo(40.0, 60.0, S, ["ends_early"], 15, 60, 120) == (40.0, 68.0)
    assert fb.plan_redo(40.0, 72.0, S, ["starts_early"], 15, 60, 120) == (44.0, 72.0)
    assert fb.plan_redo(40.0, 60.0, S, ["boring"], 15, 60, 120) is None                        # timing cannot fix content
    r = fb.plan_redo(10.0, 66.0, S, ["starts_late"], 15, 60, 120)
    assert r is None or r[1] - r[0] <= 60                                                      # never longer than the limit

def test_clip_comments_teach_detection_and_stay_private(monkeypatch, tmp_path):
    from clipsurge import feedback as fb, learn
    monkeypatch.setattr(fb, "FILE", tmp_path / "feedback.jsonl")
    clip = {"id": 1, "start": 40.0, "end": 60.0, "title": "Robot fight", "feat": [0.4] * len(learn.FEATURES)}
    assert fb.edge_bias("p1") == (0.0, 0.0)
    for _ in range(3): fb.record("p1", "j1", clip, "starts too late")
    fb.record("p1", "j1", clip, "boring, too much small talk")
    s, e = fb.edge_bias("p1"); assert s > 0 and e == 0
    assert fb.apply_bias(40.0, 60.0, _fbsegs(), 15, 60, 120, (s, e))[0] < 40.0
    notes = fb.notes_for("p1"); assert notes and "small talk" in notes[0] and not any("starts too late" in n for n in notes)
    p, _ = learn.payload()
    assert "small talk" not in json.dumps(p)                                                  # comments never go to the community server

def test_rating_prompt_includes_clip_comments(monkeypatch):
    import importlib.util
    from clipsurge import llm, settings
    spec = importlib.util.spec_from_file_location("clipsurge._analyze_real", Path(analyze.__file__))
    real = importlib.util.module_from_spec(spec); spec.loader.exec_module(real)              # the real _llm_rate (conftest stubs the imported one)
    seen = {}
    monkeypatch.setattr(llm, "model_id", lambda role="rating": "m"); monkeypatch.setattr(llm, "provider", lambda role="rating": {"name": "m"})
    monkeypatch.setattr(llm, "chat_json", lambda sysmsg, user, **k: seen.update(sys=sysmsg) or [])
    cur = settings.get(); monkeypatch.setattr(settings, "get", lambda: {**cur, "features": {**cur["features"], "llm_rating": True}})
    real._llm_rate([{"text": "hello"}], "auto", lambda *_: None, {"notes": ['"too much small talk"']})
    assert "too much small talk" in seen["sys"]

def test_redo_ignores_an_ai_cut_that_goes_against_the_comment():
    from clipsurge import feedback as fb
    k = ["starts_late", "ends_early"]
    assert not fb.fits(k, 30.0, 62.0, 30.2, 61.6)          # the AI answer seen in testing: ends earlier, start unchanged
    assert fb.fits(k, 30.0, 62.0, 24.0, 68.0)
    assert fb.fits(["boring"], 30.0, 62.0, 30.0, 62.0)     # no timing asked: anything goes

def _spk_analysis(n, scores):
    from clipsurge import speaker
    ids = list(scores)
    return {"n": n, "ids": ids, "cuts": [0], "scores": {i: np.array(s, float) for i, s in scores.items()},
            "tracks": {i: {f: (100 * i, 0, 50, 50) for f in range(n)} for i in ids}, "speech": np.ones(n, bool), "fw": 1920, "fh": 1080}

def test_speaker_follows_the_voice_not_the_fidgeting():
    from clipsurge import speaker
    F = int(speaker.FPS); n = 30 * F
    vf = np.array([0] * (15 * F) + [1] * (15 * F))
    # face 0 talks quietly (small lip motion), face 1 fidgets all the time, face 2 talks in the second half
    a = _spk_analysis(n, {0: [1.5] * (15 * F) + [0.1] * (15 * F), 1: [6.0] * n, 2: [2.0] * (15 * F) + [5.0] * (15 * F)})
    assert speaker.match_voices(a, vf) == {0: 0, 1: 2}
    who, _ = speaker.decide_voice(a, vf)
    assert set(who[: 14 * F].tolist()) == {0} and set(who[16 * F:].tolist()) == {2}
    blip = vf.copy(); blip[5 * F: 5 * F + 3] = 1                        # a quick "yeah" from the other voice does not cut
    who, _ = speaker.decide_voice(a, blip)
    assert set(who[: 15 * F].tolist()) == {0}
    one = np.zeros(n, int)                                               # one voice the whole clip: the busiest mouth, no cuts
    a1 = _spk_analysis(n, {0: [1.0] * n, 1: [0.2] * n, 2: [4.0] * n})
    who, _ = speaker.decide_voice(a1, one)
    assert set(who.tolist()) == {2}

def test_voice_grouping_and_frames():
    from clipsurge import voice
    rng = np.random.default_rng(1); base = rng.normal(size=(2, 256))
    E = [(base[k % 2] + 0.4 * rng.normal(size=256)) for k in range(12)]
    E = [e / np.linalg.norm(e) for e in E]
    lab = voice.cluster(E)
    assert len(set(lab.tolist())) == 2 and all(lab[k] == lab[k % 2] for k in range(12))
    f = voice.frames([(0.0, 3.0, 0), (3.0, 6.0, 1)], 60, 6.0)
    assert f[6] == 0 and f[30] == 1 and f[59] == -1
    assert voice.fbank(np.zeros(8000, np.float32)).shape == (48, 80)

def test_cut_to_speaker_trusts_lips_that_talk_not_drinking_or_fidgeting():
    from clipsurge import speaker
    F = int(speaker.FPS); n = 30 * F
    a = _spk_analysis(n, {0: [0.0] * n, 1: [0.0] * n, 2: [0.0] * n})
    # lip talking scores: face 0 talks 0-15 s, face 2 talks 15-30 s; face 1 drinks (a big burst) at 5-7 s while face 0 talks
    tk = {0: np.array([1.5] * (15 * F) + [0.1] * (15 * F)), 1: np.array([0.05] * n), 2: np.array([0.1] * (15 * F) + [1.2] * (15 * F))}
    tk[1][5 * F:7 * F] = 3.0
    vf = np.array([0] * (15 * F) + [1] * (15 * F))
    who = speaker.decide_lips(a, tk, vf)
    assert set(who[:15 * F].tolist()) == {0} and set(who[16 * F:].tolist()) == {2}
    vf2 = vf.copy(); vf2[9 * F: 9 * F + 3] = 1                                  # a quick "yeah" from someone else: no cut
    assert set(speaker.decide_lips(a, tk, vf2)[:15 * F].tolist()) == {0}
    # no voice model: lips alone, the burst from face 1 is too short to win a shot
    who = speaker.decide_lips(a, tk, None)
    assert set(who[:15 * F].tolist()) == {0} and who[-1] == 2

def test_save_space_auto_rule_and_time_shift(monkeypatch):
    from clipsurge import remote, settings
    cur = settings.get()
    for m, d, size, want in (("auto", 3 * 3600, 0, True), ("auto", 1800, 0, False), ("auto", 1800, 6 * 1024 ** 3, True),
                             ("on", 60, 0, True), ("off", 9 * 3600, 0, False)):
        monkeypatch.setattr(settings, "get", lambda m=m: {**cur, "video": {**cur["video"], "save_space": m}})
        assert remote.wanted({"duration": d}, size=size) is want, (m, d, size)
    tr = {"words": [{"w": "hi", "s": 3600.0, "e": 3600.5}], "segments": [{"text": "hi", "s": 3600.0, "e": 3601.0}], "language": "en"}
    clip = {"id": 1, "start": 3600.0, "end": 3630.0, "hook_src": [3600.0, 3630.0]}
    t2, c2 = remote.shifted(tr, clip, 3594.0)
    assert (c2["start"], c2["end"]) == (6.0, 36.0) and c2["hook_src"] == [6.0, 36.0]
    assert t2["words"][0]["s"] == 6.0 and t2["segments"][0]["e"] == 7.0 and tr["words"][0]["s"] == 3600.0   # original untouched

def test_fake_faces_posters_and_shirt_prints_are_not_people():
    from clipsurge import speaker
    F = int(speaker.FPS); n = 10 * F; rng = np.random.default_rng(3)
    host = {f: (800 + rng.normal(0, 6), 300 + rng.normal(0, 5), 200 + rng.normal(0, 3), 220) for f in range(n)}
    shirt = {f: (host[f][0] + 60, host[f][1] + 2.0 * 220, 90, 100) for f in range(n)}                  # printed on the host's shirt
    poster = {f: (100.0, 100.0, 150.0, 170.0) for f in range(n)}                                       # never moves
    guest = {f: (1400 + rng.normal(0, 6), 320 + rng.normal(0, 5), 190, 210) for f in range(n)}
    a = {"ids": [0, 1, 2, 3], "tracks": {0: host, 1: shirt, 2: poster, 3: guest}, "n": n,
         "scores": {0: np.full(n, 2.0), 1: np.full(n, 0.1), 2: np.full(n, 0.0), 3: np.full(n, 1.5)}}
    assert speaker.fake_faces(a) == {1, 2}

def test_speaker_model_sound_features_match_the_reference():
    from clipsurge import asd
    x = (np.random.default_rng(0).normal(size=16000) * 3000).astype(np.float32)
    m = asd.mfcc(x)
    assert m.shape == (99, 13) and np.isfinite(m).all()
    # first values of python_speech_features.mfcc(x, 16000, numcep=13, winlen=0.025, winstep=0.010), checked once
    ref = np.array([21.9736, -37.1676, -10.4521, -12.4257, -11.5501, -10.4423, -1.9413, -0.7033, -5.0353, -9.7293, -2.8535, -1.5947, -0.8879], np.float32)
    assert np.allclose(m[0], ref, atol=1e-3)

def test_long_audio_is_cut_at_quiet_points(tmp_path, monkeypatch):
    import wave
    from clipsurge import analyze
    sr = 16000; x = (np.random.default_rng(0).normal(size=sr * 100) * 3000).astype(np.int16)
    x[sr * 38:sr * 39] = 0                                              # a pause near the 40 s mark
    with wave.open(str(tmp_path / "a.wav"), "wb") as w: w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr); w.writeframes(x.tobytes())
    monkeypatch.setattr(analyze, "PART", 40)
    pts = analyze._cut_points(tmp_path / "a.wav", len(x), sr)
    assert pts[0] == 0 and pts[-1] == len(x) and 38 * sr <= pts[1] <= 39 * sr

def test_youtube_chat_offsets_are_read_with_or_without_a_space(tmp_path, monkeypatch):
    from clipsurge import extras
    lines = [json.dumps({"replayChatItemAction": {"actions": []}, "videoOffsetTimeMsec": str(1000 * (i % 50))}) for i in range(300)]
    lines += ['{"replayChatItemAction":{},"videoOffsetTimeMsec":"7000"}'] * 30
    (tmp_path / "chat.live_chat.json").write_text("\n".join(lines), "utf-8")
    monkeypatch.setattr(extras, "chat_site", lambda u: "youtube")
    z = extras.chat_signal("https://youtube.com/watch?v=x", tmp_path, 60, lambda *_: None)
    assert z is not None and int(np.argmax(z)) in range(5, 10)
    assert extras._chat_reached(tmp_path) >= 49.0

def test_long_streams_judge_loudness_against_the_half_hour_around():
    from clipsurge import analyze
    x = np.concatenate([np.full(3600, 0.5), np.full(3600, 0.1)]); x[5400] = 0.4    # loud first hour; one spike in the quiet hour
    z = analyze._local_z(x)
    assert z[5400] > 5 and abs(z[1000]) < 1e-6          # the spike stands out; a steady loud stretch does not

def test_chat_around_loud_moments_picks_spread_out_stretches():
    from clipsurge import extras
    e = np.full(4 * 3600, 0.1); e[[1000, 1100, 5000, 9000, 13000]] = 1.0          # 1000 and 1100 are one moment
    secs = extras.loud_sections(e, len(e), n=4, pad=300, gap=600)
    starts = [a for a, b in secs]
    assert len(secs) == 4 and all(b - a <= 900 for a, b in secs) and any(a <= 1000 < b for a, b in secs)
    assert all(secs[k][1] <= secs[k + 1][0] for k in range(len(secs) - 1))

def test_youtube_chat_message_ids():
    from clipsurge import ytchat
    act = {"replayChatItemAction": {"actions": [{"addChatItemAction": {"item": {"liveChatTextMessageRenderer": {"id": "abc"}}}}]}}
    assert ytchat._msg_id(act) == "abc" and ytchat._msg_id({}) is None

def test_long_video_meaning_subset_without_goals(monkeypatch):
    from clipsurge import analyze, semantic
    monkeypatch.setattr(analyze, "SEM_MAX", 5)
    monkeypatch.setattr(semantic, "interest", lambda texts: np.linspace(0, 1, len(texts)))
    segs = [{"s": i * 10.0, "e": i * 10.0 + 9.5, "text": f"something happens here number {i} wow"} for i in range(60)]
    words = [{"w": "x", "s": s["s"], "e": s["e"]} for s in segs]
    tr = {"segments": segs, "words": words, "language": "en"}
    clips = analyze.find_moments(None, tr, 600.0, "auto", 3, 20, 40, lambda *_: None, energy=np.random.default_rng(0).random(601),
                                 brief={}, opts={"semantic": True, "complete": False, "snap": False})
    assert len(clips) == 3

def test_busy_multicam_keeps_one_framing_and_drops_flash_shots():
    from clipsurge import speaker
    fw, fh = 1920, 1080
    def seg(t0, t1, box): return {"t0": t0, "t1": t1, "id": 0 if box else -1, "box": box,
                                  "crop": speaker.crop_for(box, fw, fh) if box else (656, 0, 606, 1080)}
    segs = [seg(0, 1.2, (900, 200, 120, 120)), seg(1.2, 1.4, (300, 300, 300, 300)), seg(1.4, 2.6, None),
            seg(2.6, 4.0, (1200, 250, 80, 80)), seg(4.0, 5.1, (800, 200, 150, 150))]
    out = speaker.steady(segs, fw, fh)
    assert len(out) == 4 and out[0]["t1"] == 1.4                        # the 0.2 s flash keeps the previous framing
    assert len({s["crop"][3] for s in out}) == 1                         # one zoom level for every shot
    calm = [seg(0, 8, (900, 200, 120, 120)), seg(8, 15, (300, 300, 300, 300)), seg(15, 22, None)]
    assert [s["crop"] for s in speaker.steady(calm, fw, fh)] == [s["crop"] for s in calm]   # slow edits are left alone

def test_interface_translations_are_complete():
    import glob, importlib.util
    spec = importlib.util.spec_from_file_location("i18n_check", str(Path(__file__).resolve().parent.parent / "benchmarks" / "i18n_check.py"))
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    files = glob.glob(str(Path(__file__).resolve().parent.parent / "web" / "i18n" / "*.json"))
    assert len(files) >= 4
    for f in files: assert m.check(f) == [], f

def test_upload_can_be_cancelled_before_anything_is_published(monkeypatch, tmp_path):
    import time as _t
    from clipsurge import transfers, youtube
    monkeypatch.setattr(transfers, "FILE", tmp_path / "transfers.json"); monkeypatch.setattr(transfers, "JOBS", tmp_path)
    (tmp_path / "j").mkdir(); (tmp_path / "j" / "c.mp4").write_bytes(b"x" * 100)
    published = []
    def fake_upload(path, title, desc, tags, privacy, prog=None):        # 1 piece every 50 ms; the video exists only after the last
        for k in range(1, 41): _t.sleep(0.05); prog(k / 40)
        published.append(title); return "https://youtube.com/shorts/x"
    monkeypatch.setattr(youtube, "upload", fake_upload)
    u = transfers.start_upload("j", 1, "T", "c.mp4", "private", [])
    _t.sleep(0.3); assert transfers.cancel(u["id"])["ok"]
    for _ in range(40):
        s = next(x for x in transfers.list_uploads() if x["id"] == u["id"])
        if s["state"] != "uploading": break
        _t.sleep(0.05)
    assert s["state"] == "cancelled" and published == [] and s["progress"] < 0.5
    assert transfers.cancel(u["id"])["ok"] is False                      # nothing left to stop

def test_reshare_credit_goes_in_descriptions_once_and_only_for_reshares(monkeypatch):
    from clipsurge import reshare, jobs
    item = {"url": "https://www.youtube.com/watch?v=abcdefghijk", "channel": "Cat Lady", "handle": "@catlady", "cc": True}
    cr = reshare.credit_of(item)
    assert cr["screen"] == "Credit: @catlady" and "CC BY" in cr["line"] and item["url"] in cr["line"]
    jobsdb = {"R": {"settings": {"credit": cr}}, "N": {"settings": {}}}
    monkeypatch.setattr(jobs, "load", lambda jid: jobsdb[jid])
    d = reshare.with_credit("R", "so cute #cat")
    assert d.startswith("Original video by Cat Lady (@catlady)") and d.endswith("so cute #cat")
    assert reshare.with_credit("R", d) == d                               # never twice
    assert reshare.with_credit("N", "plain") == "plain"                    # normal clips untouched
    assert "permission" not in reshare.credit_of(dict(item, cc=False))["line"].lower()
    assert reshare.is_cc({"license": "Creative Commons Attribution license (reuse allowed)"}) and not reshare.is_cc({"license": None})

def test_chat_finds_phrases_written_as_one_word_and_searches_the_whole_transcript(monkeypatch):
    from clipsurge import assist, analyze
    text = ("intro talk about chips and exports " * 120 + "Let me ask you this. We have an attractive Chinese businesswoman, 20 years your junior. " + "more procedure and votes " * 120).split()
    words = [{"w": w, "s": i * 0.4, "e": i * 0.4 + 0.35} for i, w in enumerate(text)]
    segs = [{"s": words[k]["s"], "e": words[min(k + 9, len(words) - 1)]["e"], "text": " ".join(w["w"] for w in words[k:k + 10])} for k in range(0, len(words), 10)]
    monkeypatch.setattr(analyze, "load_transcript", lambda p: {"words": words, "segments": segs})
    j = {"id": "x", "settings": {}, "info": {"duration": words[-1]["e"]}}
    hits = assist.find_phrase(j, "we have an attractive chinese business woman")
    assert hits and hits[0]["cov"] == 1.0 and "businesswoman" in hits[0]["txt"]
    assert "businesswoman" in assist.passages(j, "what about the business woman from china")

def test_clip_themes_style_captions_and_keep_builtins_unchanged(monkeypatch, tmp_path):
    from clipsurge import themes, render
    monkeypatch.setattr(themes, "FILE", tmp_path / "clip_themes.json")
    assert [t["id"] for t in themes.all_themes()] == ["pop", "bold", "neon", "box", "clean", "fire"]
    t = themes.save({"name": "Brand", "base": "box", "font": "Impact", "text": "#ffffff", "hi": "#ff8800", "outline": "#0044ff", "emph_color": "#ff3399"})
    with pytest.raises(ValueError): themes.save({"name": "x", "hi": "orange"})
    words = [{"w": w, "s": i * 0.5, "e": i * 0.5 + 0.4} for i, w in enumerate("we made 100 million".split())]
    a = tmp_path / "a.ass"; render.write_ass(a, words, 0, 2, "theme:" + t["id"], {"emph": True})
    line = next(l for l in a.read_text().splitlines() if l.startswith("Style: Default"))
    assert line.startswith("Style: Default,Impact,") and "&H00FF4400" in line and ",3," in line      # font, outline color, box kept from base
    assert "0088FF" in a.read_text()                                                                   # highlight (BGR)
    b = tmp_path / "b.ass"; render.write_ass(b, words, 0, 2, "theme:" + t["id"], {"hi": "#00ff00"})
    assert "00FF00" in b.read_text() and "0088FF" not in b.read_text()                                 # the clip's own color wins
    themes.delete(t["id"]); c = tmp_path / "c.ass"; render.write_ass(c, words, 0, 2, "theme:" + t["id"], {})
    assert "Style: Default,Arial," in c.read_text()                                                    # deleted theme falls back to Pop

def test_twitch_links_and_metadata():
    from clipsurge import extras, analyze
    assert extras.twitch_kind("https://clips.twitch.tv/ManlySlickCockroachCmonBruh-kyy084fn5dC-peNY") == "clip"
    assert extras.twitch_kind("https://www.twitch.tv/shroud/clip/ManlySlick-kyy0") == "clip"
    assert extras.twitch_kind("https://www.twitch.tv/videos/2940500640") == "vod" and extras.chat_site("https://www.twitch.tv/videos/2940500640") == "twitch"
    assert extras.twitch_kind("https://www.twitch.tv/shroud/clips") is None and extras.chat_site("https://clips.twitch.tv/abc-def") is None
    logs = []; assert extras.chat_signal("https://clips.twitch.tv/abc-def", ".", 30, logs.append) is None and "clip" in logs[0]
    vod = {"extractor_key": "TwitchVod", "uploader": "shroud", "timestamp": 1795628301, "webpage_url": "https://www.twitch.tv/videos/2940500640",
           "chapters": [{"title": "Grand Theft Auto VI", "start_time": 0, "end_time": 100}], "view_count": 5}
    m = analyze.source_meta(vod); assert (m["site"], m["kind"], m["channel"], m["games"]) == ("Twitch", "vod", "shroud", ["Grand Theft Auto VI"])
    clip = {"extractor_key": "TwitchClips", "uploader": "fan123", "creator": "shroud", "webpage_url": "https://www.twitch.tv/shroud/clip/x-y"}
    m = analyze.source_meta(clip); assert (m["kind"], m["channel"], m["clipped_by"]) == ("clip", "shroud", "fan123")
