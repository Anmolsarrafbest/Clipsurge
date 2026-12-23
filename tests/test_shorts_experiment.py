import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

GA = Path(__file__).resolve().parents[1] / "GameplayAutomation"
for _p in (GA, GA / "analytics", GA / "tools"):
    sys.path.insert(0, str(_p))
import analytics_feedback
import run_gameplay as app
import shorts_experiment as experiment
import shorts_inventory as inventory
import shorts_report as report
import youtube_upload


def test_one_hit_requires_verified_damage_over_four_lakh():
    rules = app.game_presets
    source = dict(game="Genshin Impact", duration=120)
    for amount, verified, allowed in [(25000, True, False), (399999, True, False),
                                      (400000, True, False), (400001, False, False),
                                      (400001, True, True)]:
        event = dict(time=20, observed=amount, verified=verified, category="combat")
        data = dict(events=[event], peaks=[], activity=[.8] * 240)
        assert bool(experiment.continuous(source, data)) == allowed
        assert bool(rules.plan("unused", "genshin-impact", 120, [],
                               genshin_events=([event], []))) == allowed
        assert experiment.low_damage(dict(game=source["game"], damage=amount)) == (amount <= 400000)
        assert rules.low_hit_title(f"{amount:,} Damage in One Hit | Genshin Impact") == (amount <= 400000)
    assert rules.low_hit_title("4,00,000 Damage in One Hit")
    assert not rules.low_hit_title("A Genshin Story")


def test_inventory_matches_distinct_moments_and_freezes(tmp_path):
    root = tmp_path / "in"
    game = root / "Fortnite"
    game.mkdir(parents=True)
    source = game / "match.mp4"
    source.write_bytes(b"original")
    excluded = game / "preview.mp4"
    excluded.write_bytes(b"private")
    info = {"format": {"duration": "400"}, "streams": [{"codec_type": "video", "width": 1920, "height": 1080}]}
    args = app, root, tmp_path / "out", tmp_path, {}, [excluded], set(), 0
    with patch.object(app, "ROOT", tmp_path / "automation"), patch.object(app, "media_info", return_value=info):
        snapshot = inventory.freeze(*args)
        (game / "future.mp4").write_bytes(b"future")
        assert inventory.freeze(*args) == snapshot
    assert len(snapshot["sources"]) == 1
    peaks = [{"time": t, "confidence": .8} for t in (20, 100, 180, 260)]
    scan = dict(events=[], peaks=peaks, activity=[.55] * 800)
    with patch.object(experiment, "scan", return_value=scan) as detector, patch.object(
            experiment, "signatures", side_effect=lambda name, start, length: [round(start)]):
        plan = experiment.prepare(app, snapshot, tmp_path, {})
        assert experiment.prepare(app, snapshot, tmp_path, {}) == plan
        detector.assert_called_once()
    cuts = sorted((r["cuts"][0]["start"], r["cuts"][0]["end"]) for r in plan["assignments"])
    assert len(cuts) == 4
    assert all(right <= left for (_, right), (left, _) in zip(cuts, cuts[1:]))
    assert [r["group"] for r in plan["assignments"]] == ["A", "B", "B", "A"]
    assert source.read_bytes() == b"original"


def test_retention_and_duplicates():
    assert inventory.duplicate([15] * 8, [14])
    assert not inventory.duplicate([15] * 8, [0xffff])
    assert report.plateau([dict(views=n, feed=n) for n in (1107, 381, 1, 0)])
    assert not report.plateau([dict(views=n, feed=n) for n in (1107, 1, 200)])


def test_decision_needs_six_pairs_and_watch_time():
    rows = [dict(pair=i, group=group, complete=True, hours=169, views=views,
                 late_feed=feed, estimatedMinutesWatched=100)
            for i in range(6) for group, views, feed in [("A", 900, 0), ("B", 1400, 50)]]
    assert report.decision(rows)["recommendation"] == "Favor action-first cuts"
    assert report.decision(rows[:-2])["recommendation"].startswith("Exploratory")
    for row in rows[1::2]:
        row["estimatedMinutesWatched"] = 80
    assert report.decision(rows)["recommendation"] == "Inconclusive"


def test_feed_calendar_and_report(tmp_path):
    cache = tmp_path / inventory.TRIAL
    cache.mkdir()
    (cache / "inventory.json").write_text('{"sources": {}, "archives": 0}')
    item = dict(slot="a", pair=1, group="A", fp="x", category="fight", game="Delta Force")
    (cache / "plan.json").write_text(json.dumps({"assignments": [item]}))
    state = {"a": dict(experiment=inventory.TRIAL, youtube_id="a1234567890", length=61,
                       uploaded_at="2026-12-01T15:00:00+00:00", short_session="secret", title="<game>")}
    api = MagicMock()
    query = api.reports.return_value.query
    query.return_value.execute.side_effect = [
        {"columnHeaders": [{"name": "insightTrafficSourceType"}, {"name": "views"}],
         "rows": [["SHORTS", n], ["YT_SEARCH", 1]]} for n in (1100, 300, 2, 1, 0, 2, 1)]
    with patch.object(youtube_upload, "youtube_analytics_client") as client, patch.object(
            analytics_feedback, "fetch_video_metrics", return_value={"views": 1413, "estimatedMinutesWatched": 90}):
        client.return_value.__enter__.return_value = api
        analytics_feedback.refresh(state, tmp_path, now=datetime(2026, 12, 17, tzinfo=timezone.utc))
    assert query.call_count == 7
    result = json.loads((tmp_path / "shorts-experiment.json").read_text())
    assert result["rows"][0]["late_feed"] == 6
    assert result["rows"][0]["plateau"]
    assert "secret" not in json.dumps(result)
    assert "&lt;game&gt;" in (tmp_path / "shorts-experiment.html").read_text(encoding="utf-8")


def test_scheduler_respects_queue_and_trial_cap(tmp_path, monkeypatch):
    monkeypatch.setattr(app, "ROOT", tmp_path)
    (tmp_path / "config.json").write_text(json.dumps(dict(youtube_privacy="private", max_shorts_per_day=6,
                                                          shorts_experiment=inventory.TRIAL)))
    inputs = tmp_path / "in"
    inputs.mkdir()
    state = {"_meta": {}}
    for name in ("one", "two", "three", "legacy"):
        reel = tmp_path / (name + ".mp4")
        reel.write_bytes(name.encode())
        state[name] = dict(reel=str(reel), status="awaiting-upload", game="Fortnite")
        if name != "legacy":
            state[name]["experiment"] = inventory.TRIAL
    monkeypatch.setattr(youtube_upload, "ready", lambda: True)
    uploaded = []
    def upload(reel, *args, **kwargs):
        uploaded.append(reel.stem)
        return "a1234567890"
    monkeypatch.setattr(youtube_upload, "upload", upload)
    with patch.object(inventory, "freeze", return_value={"sources": {}}), patch.object(
            experiment, "prepare", return_value={"assignments": []}):
        for _ in range(2):
            app._run_nightly(inputs, tmp_path / "out", tmp_path / "db.sqlite", state, 0, True)
    assert uploaded == ["legacy", "one", "two"]
    assert state["three"]["status"] == "awaiting-upload"


def test_interrupted_render_reuses_pair_without_resending(tmp_path, monkeypatch):
    monkeypatch.setattr(app, "ROOT", tmp_path)
    (tmp_path / "config.json").write_text(json.dumps(dict(youtube_privacy="private", delta_weekly_highlights=True,
                                                          shorts_experiment=inventory.TRIAL)))
    inputs = tmp_path / "in"
    source = inputs / "Fortnite" / "match.mp4"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"raw")
    fp = app.file_fingerprint(source)
    cache = tmp_path / inventory.TRIAL
    cache.mkdir()
    snapshot = {fp: dict(path=str(source), original=str(source), game="Fortnite", version=[4, source.stat().st_mtime_ns])}
    (cache / "inventory.json").write_text(json.dumps(dict(sources=snapshot, archives=0)))
    slots = [dict(slot=f"trial-{group}", group=group, game="Fortnite", fp=fp, category="combat", pair=1,
                  cuts=[dict(start=start, end=start + length, first_cue=start + .5)])
             for group, start, length in [("A", 0, 61), ("B", 100, 22)]]
    (cache / "plan.json").write_text(json.dumps(dict(assignments=slots, detected={fp: 2})))
    calls = []
    def render(app, source, item, folder):
        calls.append(item["group"])
        if len(calls) == 2:
            raise RuntimeError("interrupted")
        folder.mkdir(parents=True)
        reel = folder / "reel.mp4"
        reel.write_bytes(item["group"].encode())
        return reel, dict(mode="arena-action", length=61 if item["group"] == "A" else 22, title="match",
                          lead_seconds=.5, payoff_offset=.5, crop_mode="centered-9:16")
    monkeypatch.setattr(experiment, "render", render)
    monkeypatch.setattr(youtube_upload, "ready", lambda: True)
    upload = MagicMock(side_effect=["a1234567890", "b1234567890"])
    monkeypatch.setattr(youtube_upload, "upload", upload)
    db = tmp_path / "test.sqlite"
    for attempt in range(3):
        state = app.load_state(db)
        status = app._run_nightly(inputs, tmp_path / "out", db, state, 0, True)
        assert status == int(attempt == 0)
    assert calls == ["A", "B", "B"]
    assert upload.call_count == 2
    assert source.read_bytes() == b"raw"
    assert app.load_state(db)["trial-B"]["youtube_id"] == "b1234567890"


def test_shorts_only_blocks_full_uploads_and_priority_after_rename(tmp_path, monkeypatch):
    monkeypatch.setattr(app, "ROOT", tmp_path)
    inputs = tmp_path / "in"
    inputs.mkdir()
    original = inputs / "original.mp4"
    renamed = inputs / "renamed.mp4"
    renamed.write_bytes(b"gameplay")
    fp = app.file_fingerprint(renamed)
    config = dict(youtube_privacy="private", upload_full_video=True, shorts_only_sources={str(original): fp})
    (tmp_path / "config.json").write_text(json.dumps(config))
    assert app.shorts_only(config, original, None)
    assert not app.shorts_only(config, inputs / "other.mp4", "other")
    reel = tmp_path / "short.mp4"
    reel.write_bytes(b"short")
    state = {"parent": dict(source_path=str(renamed), fingerprint=fp, game="Genshin Impact",
                            status="experiment-source", full_upload_attempt="retry"),
             "child": dict(recording_key="parent", reel=str(reel), status="awaiting-upload",
                           game="Genshin Impact")}
    monkeypatch.setattr(youtube_upload, "ready", lambda: True)
    with (patch.object(youtube_upload, "upload", return_value="a1234567890") as upload,
          patch.object(youtube_upload, "upload_full_video") as full,
          patch.object(youtube_upload, "_client") as client,
          patch.object(app, "media_info") as probe):
        app._run_nightly(inputs, tmp_path / "out", tmp_path / app.LEDGER_FILENAME, state, 0, True)
        upload.assert_called_once()
        full.assert_not_called()
        assert state["child"]["status"] == "fully_uploaded"
        app.upload_priority_now([renamed], tmp_path)
        client.assert_called_once()
        probe.assert_not_called()
