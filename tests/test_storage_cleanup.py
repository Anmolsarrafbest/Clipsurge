"""Only synthetic files, injected clients and isolated ledgers."""
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from GameplayAutomation.tools import episode_splitter as es
import storage_cleanup as sc
import run_gameplay as app

NOW = datetime(2027, 1, 1, tzinfo=timezone.utc)


def item(vid="id", scheduled=False):
    status = dict(uploadStatus="processed", privacyStatus="public")
    if scheduled:
        status.update(privacyStatus="private", publishAt="2027-02-01T00:00:00Z")
    return dict(id=vid, status=status, processingDetails=dict(processingStatus="succeeded"))


def client(*items):
    api = MagicMock()
    api.videos.return_value.list.return_value.execute.return_value = {"items": list(items)}
    return api


@pytest.fixture
def ledger(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTO_CLEANUP_UPLOADED_EXPORTS", "true")
    monkeypatch.setenv("AUTO_CLEANUP_MIN_AGE_MINUTES", "15")
    monkeypatch.setenv("AUTO_CLEANUP_ALLOW_SCHEDULED", "true")
    file = tmp_path/"exports"/"Game"/"Shorts"/"clip.mp4"
    file.parent.mkdir(parents=True)
    file.with_suffix(".wav").write_bytes(b"audio")
    file.write_bytes(b"clip")
    (file.parent/"source.json").write_text("{}")
    row = dict(reel=str(file), reel_fingerprint=app.reel_digest(file), youtube_id="id",
               uploaded_at=(NOW-timedelta(minutes=20)).isoformat(), status="fully_uploaded")
    return file, {"clip":row}


def run(ledger, api, **kwargs):
    file, state = ledger
    return sc.run_storage_cleanup(state, api, output_root=file.parents[2], now=NOW, **kwargs)


def test_public_and_idempotent(ledger):
    file, state = ledger
    (file.parent / "youtube-id.png").write_bytes(b"thumb")
    api = client(item())
    run(ledger, api)
    assert not file.exists() and not file.with_suffix(".wav").exists()
    assert not (file.parent / "source.json").exists()
    assert not (file.parent / "youtube-id.png").exists()
    # Top-level exports/<Game>/Shorts stays intact.
    assert file.parent.exists()
    assert state["clip"]["freed_bytes"] == 16 and state["clip"]["local_file_cleaned_at"]
    run(ledger, api)
    api.videos.return_value.list.assert_called_once()


def test_prunes_empty_nested_video_folder_keeps_shorts_root(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTO_CLEANUP_UPLOADED_EXPORTS", "true")
    monkeypatch.setenv("AUTO_CLEANUP_MIN_AGE_MINUTES", "15")
    monkeypatch.setenv("AUTO_CLEANUP_ALLOW_SCHEDULED", "true")
    out = tmp_path / "exports"
    nested = out / "Delta-Force" / "Long Videos" / "2026-12-19" / "week-1" / "full"
    nested.mkdir(parents=True)
    vid = nested / "video.mp4"
    vid.write_bytes(b"vid")
    (nested / "source.json").write_text("{}")
    (nested / "youtube-id.jpg").write_bytes(b"jpg")
    state = {"v": dict(
        reel=str(vid), reel_fingerprint=app.reel_digest(vid), youtube_id="id",
        uploaded_at=(NOW - timedelta(minutes=20)).isoformat(), status="fully_uploaded",
    )}
    sc.run_storage_cleanup(state, client(item()), output_root=out, now=NOW)
    assert not nested.exists()
    assert not nested.parent.exists()
    assert (out / "Delta-Force" / "Long Videos").is_dir()


def test_keeps_source_json_and_folder_when_sibling_video_exists(ledger):
    file, state = ledger
    sibling = file.parent / "other.mp4"
    sibling.write_bytes(b"keep-me")
    (file.parent / "youtube-id.png").write_bytes(b"thumb")
    run(ledger, client(item()))
    assert not file.exists()
    assert not (file.parent / "youtube-id.png").exists()
    assert sibling.exists()
    assert (file.parent / "source.json").exists()
    assert file.parent.exists()


@pytest.mark.parametrize("allow", [False, True])
def test_scheduled(ledger, monkeypatch, allow):
    monkeypatch.setenv("AUTO_CLEANUP_ALLOW_SCHEDULED", str(allow))
    run(ledger, client(item(scheduled=True)))
    assert ledger[0].exists() != allow


@pytest.mark.parametrize("field,value", [
    ("uploadStatus","uploaded"), ("uploadStatus","failed"), ("uploadStatus","rejected"),
    ("processingStatus","processing"), ("processingStatus","failed"), ("processingStatus","terminated"),
    ("failureReason","codec"), ("rejectionReason","duplicate"), ("privacyStatus","private"),
    ("privacyStatus","unlisted"), ("missing",None)])
def test_ineligible(ledger, field, value):
    v = item()
    v["processingDetails" if field=="processingStatus" else "status"][field] = value
    run(ledger, client() if field == "missing" else client(v))
    assert ledger[0].exists() and ledger[0].with_suffix(".wav").exists()


@pytest.mark.parametrize("reason", ["secondary", "edit", "age", "changed", "link"])
def test_holds(ledger, reason, monkeypatch):
    file, state = ledger
    if reason == "secondary":
        state["clip"]["upload_targets"] = {"instagram":{"enabled":True,"status":"pending"}}
    if reason == "edit":
        state["teaser"] = dict(status="queued", cuts=[{"path":str(file)}])
    if reason == "age":
        state["clip"]["uploaded_at"] = NOW.isoformat()
    if reason == "changed":
        file.write_bytes(b"replacement")
    if reason == "link":
        import os
        original = Path.stat
        def linked(path, **kwargs):
            result = original(path, **kwargs)
            if path == file:
                fields = list(result)
                fields[3] = 2
                return os.stat_result(fields)
            return result
        monkeypatch.setattr(Path, "stat", linked)
    run(ledger, client(item()))
    assert file.exists()


@pytest.mark.parametrize("flags", [["--cleanup-dry-run"], ["--local-only","--cleanup-only"]])
def test_cli_preview(ledger, monkeypatch, flags, capsys):
    import youtube_upload
    file, state = ledger
    directory = file.parents[3]/"state"
    state["clip"]["uploaded_at"] = (datetime.now(timezone.utc)-timedelta(hours=1)).isoformat()
    directory.mkdir()
    db = directory/app.LEDGER_FILENAME
    app.save_state(db, state)
    monkeypatch.setattr(youtube_upload, "_client", lambda: MagicMock(__enter__=lambda _: client(item())))
    monkeypatch.setattr(sys, "argv", ["run_gameplay.py","--output",str(file.parents[2]),"--state",str(directory),*flags])
    assert app.main() == 0
    output = capsys.readouterr().out
    assert "[cleanup][DRY-RUN]" in output and str(file) in output and "GB" in output
    assert file.is_file() and "local_file_cleaned_at" not in app.load_state(db)["clip"]


def test_batch():
    api = client()
    sc.fetch_statuses(api, [str(i) for i in range(65)])
    calls = api.videos.return_value.list.call_args_list
    assert [len(c.kwargs["id"].split(",")) for c in calls] == [50,15]
    assert all(c.kwargs["part"] == "status,processingDetails" for c in calls)


@pytest.mark.parametrize("flag", ["--no-cleanup", "--local-only"])
def test_nightly_opt_out(monkeypatch, tmp_path, flag):
    monkeypatch.setattr(sys, "argv", ["run_gameplay.py", "--state", str(tmp_path), flag])
    monkeypatch.setattr(app, "run_nightly", lambda *a, **kw: 0)
    monkeypatch.setattr(app, "cleanup_storage", lambda args: pytest.fail("unexpected cleanup"))
    assert app.main() == 0


def test_manifest_cleanup_keeps_pending_part(tmp_path):
    out = tmp_path/"exports"
    folder = out/"Game"/"Long Videos"
    folder.mkdir(parents=True)
    manifest = out/"longform_episodes"/"recording_schedule.json"
    files = [folder/"first.mp4",folder/"second.mp4"]
    rows = []
    for index, file in enumerate(files):
        file.write_bytes(bytes([index]))
        rows.append(dict(file=str(file), source=str(tmp_path/"absent.mp4"), sha256=app.reel_digest(file),
                         video_id=None if index else "id", uploaded_at="2026-12-30T00:00:00Z"))
    es.save(manifest, rows)
    api = client(item(scheduled=True))
    for _ in range(2):
        sc.run_storage_cleanup({},api,output_root=out,app=app,now=NOW,
                               state_file=tmp_path/"state"/app.LEDGER_FILENAME)
    assert not files[0].exists() and files[1].is_file()
    assert es.load_json(manifest)[0]["freed_bytes"] == 1
    api.videos.return_value.list.assert_called_once()


def test_single_scheduled_and_pending_short(tmp_path,monkeypatch):
    monkeypatch.setattr(es,"RECORDINGS",tmp_path/"raw")
    monkeypatch.setattr(es,"EXPORTS",tmp_path/"exports")
    monkeypatch.setattr(es,"_probe",lambda p:(2400,2))
    monkeypatch.setenv("AUTO_CLEANUP_ALLOW_SCHEDULED","true")
    raw = es.RECORDINGS/"Game"/"session.mp4"
    raw.parent.mkdir(parents=True)
    raw.write_bytes(b"raw")
    fp = app.file_fingerprint(raw)
    edit = es.EXPORTS/"Game"/"Long Videos"/f"Game-{fp.split(':')[1]}-01.mp4"
    edit.parent.mkdir(parents=True)
    edit.write_bytes(b"render")
    manifest = tmp_path/"schedule.json"
    es.save(manifest,[dict(file=str(edit),game="Game",source=str(raw),fp=fp,source_id=es.identity(raw),
             title="Gaadi nadi mein gir gayi",start=0,end=2400,scanned=True,episode=1,
             sha256=app.reel_digest(edit),video_id="id")])
    cfg = {"delete_verified_split_sources":True}
    videos = {"id":item(scheduled=True)}
    pending = {"job":dict(source_path=str(raw),status="queued")}
    assert not es.retire(raw,manifest,cfg,pending,videos)
    assert raw.exists()
    monkeypatch.setattr(es, "STATE", tmp_path/"state")
    assert not es.retire(raw,manifest,cfg,{},videos)
    cs = es.candidate_state
    cs.checkpoint(cs.directory_for(es.STATE, raw), dict(version=2, source_key=cs.source_key(raw),
                                                        candidates=[], inventory_count=0))
    assert es.retire(raw,manifest,cfg,{},videos)
    assert edit.exists() and not raw.exists()


def test_weekly_scheduled(tmp_path):
    df = app.delta_footage
    root = tmp_path/"exports"/"Delta-Force"/"Saved Footage"
    raw = tmp_path/"in"/"Delta Force"/"match.mp4"
    raw.parent.mkdir(parents=True)
    raw.write_bytes(b"source")
    fp = app.file_fingerprint(raw)
    week = "2026-12-19"
    folder = root/week/fp.split(":")[1]
    folder.mkdir(parents=True)
    fight = folder/"fight.mp4"
    fight.write_bytes(b"fight")
    entry = dict(fp=fp, source=str(raw), version=df.stamp(raw), week=week,
                 clips=[dict(name=fight.name,sha256=df.digest(fight))])
    (folder/"fights.json").write_text(json.dumps(entry))
    archive = df.register(entry,root)
    archive["verified_manifest"] = archive["manifest_hash"]
    state = {"_meta":{"delta_footage":{fp:archive}},
             "weekly":dict(game="Delta Force", delta_week=week, full_youtube_id="id",
                video_type="long_form_highlight", version=[123,1], saved_sessions=[fp]),
             "teaser":dict(recording_key="weekly",video_type="short",youtube_id="teaser")}
    api = client(dict(item(scheduled=True),snippet={"channelId":"mine"},fileDetails={"fileSize":"123"}))
    api.channels.return_value.list.return_value.execute.return_value = {"items":[{"id":"mine"}]}
    assert not df.confirmed_uploads(api,{"id"},allow_scheduled=False)
    confirmed = df.confirmed_uploads(api,{"id"},allow_scheduled=True)
    def cleanup(protected):
        df.cleanup(app,tmp_path/"in",root,state,tmp_path/"test.sqlite",confirmed,set(),
                   lambda k,r:False,lambda p,f:True,require_verified=True,protected=protected)
    cleanup({fight})
    assert fight.exists()
    cleanup(set())
    assert not fight.exists() and raw.exists()


def test_stale_temp(ledger,tmp_path):
    import os
    scratch = tmp_path/"tmp"
    scratch.mkdir()
    for name in ("temp-work.mp4","contact-sheet.jpg","sound.wav","llm_quota.json","real.mp4","model.bin"):
        f = scratch/name
        f.write_bytes(b"test")
        os.utime(f,(1,1))
    run(ledger,client(),temp_root=scratch)
    assert {f.name for f in scratch.iterdir()} == {"llm_quota.json","real.mp4","model.bin"}


def test_hold_raw_grace_window_pending_shorts_and_promote(tmp_path, monkeypatch):
    in_root = tmp_path / "raw"
    out_root = tmp_path / "exports"
    state_dir = tmp_path / "state"
    (in_root / "Far Cry 5").mkdir(parents=True)
    out_root.mkdir()
    state_dir.mkdir()
    src = in_root / "Far Cry 5" / "boring.mp4"
    src.write_bytes(b"raw-video-bytes")
    fp = app.file_fingerprint(src)
    key = str(src.resolve()).casefold()
    db = state_dir / app.LEDGER_FILENAME

    # 0. Shadow mode LONGFORM_HOLD_GRACE_DAYS=0 NEVER auto-deletes even after 30 days!
    monkeypatch.setenv("LONGFORM_HOLD_GRACE_DAYS", "0")
    state = {
        key: {
            "source_path": str(src.resolve()),
            "fingerprint": fp,
            "game": "Far Cry 5",
            "longform_status": "HOLD",
            "held_since": (NOW - timedelta(days=30)).isoformat(),
        }
    }
    ok0, reason0 = sc.can_delete_raw(state[key], pending_candidates=0, unrendered_shorts=0, now=NOW)
    assert not ok0 and "manual-only" in reason0
    sc.run_storage_cleanup(state, client(), output_root=out_root, input_root=in_root, state_file=db, app=app, now=NOW)
    assert src.exists()

    # 1. Day 6 with LONGFORM_HOLD_GRACE_DAYS=7: HOLD raw file MUST be kept.
    monkeypatch.setenv("LONGFORM_HOLD_GRACE_DAYS", "7")
    state[key]["held_since"] = (NOW - timedelta(days=6)).isoformat()
    ok6, reason6 = sc.can_delete_raw(state[key], pending_candidates=0, unrendered_shorts=0, now=NOW)
    assert not ok6 and "grace" in reason6
    sc.run_storage_cleanup(state, client(), output_root=out_root, input_root=in_root, state_file=db, app=app, now=NOW)
    assert src.exists()

    # 2. Day 8, BUT pending_candidates > 0 -> MUST still keep!
    state[key]["held_since"] = (NOW - timedelta(days=8)).isoformat()
    state[key]["pending_candidates"] = 2
    assert not sc.can_delete_raw(state[key], pending_candidates=2, unrendered_shorts=0, now=NOW)[0]
    sc.run_storage_cleanup(state, client(), output_root=out_root, input_root=in_root, state_file=db, app=app, now=NOW)
    assert src.exists()

    # 3. Day 8, unrendered_shorts > 0 -> MUST still keep!
    state[key]["pending_candidates"] = 0
    state[key]["unrendered_shorts"] = 1
    assert not sc.can_delete_raw(state[key], pending_candidates=0, unrendered_shorts=1, now=NOW)[0]
    sc.run_storage_cleanup(state, client(), output_root=out_root, input_root=in_root, state_file=db, app=app, now=NOW)
    assert src.exists()

    # 4. Dry-run at Day 8 with 0 pending -> would remove, MUST NOT unlink!
    state[key]["unrendered_shorts"] = 0
    assert sc.can_delete_raw(state[key], pending_candidates=0, unrendered_shorts=0, now=NOW)[0]
    sc.run_storage_cleanup(
        state, client(), output_root=out_root, input_root=in_root, state_file=db, app=app, now=NOW, dry_run=True,
    )
    assert src.exists()

    # 5. --promote-held overrides HOLD -> PUBLISH so cleanup refuses to delete until episodes processed!
    app.save_state(db, state)
    app.promote_held_recording(db, "boring.mp4")
    promoted = app.load_state(db)
    assert promoted[key]["longform_status"] == "PUBLISH"
    assert "held_since" not in promoted[key]
    assert promoted[key].get("promoted_at")
    assert not sc.can_delete_raw(promoted[key], pending_candidates=0, unrendered_shorts=0, episodes_verified=False, now=NOW)[0]
    sc.run_storage_cleanup(promoted, client(), output_root=out_root, input_root=in_root, state_file=db, app=app, now=NOW)
    assert src.exists()

    # HOLD expiry also requires a complete co-op inventory.
    state[key]["longform_status"] = "HOLD"
    state[key]["held_since"] = (NOW - timedelta(days=8)).isoformat()
    sc.run_storage_cleanup(state, client(), output_root=out_root, input_root=in_root, state_file=db, app=app, now=NOW)
    assert src.exists()
    from GameplayAutomation.tools import candidate_state as cs
    cs.checkpoint(cs.directory_for(state_dir, src), dict(version=2, source_key=cs.source_key(src),
                                                         candidates=[], inventory_count=0))
    sc.run_storage_cleanup(state, client(), output_root=out_root, input_root=in_root, state_file=db, app=app, now=NOW)
    assert not src.exists()
    assert state[key]["raw_cleaned_at"]
