"""Local regression tests for the unattended handoffs."""
import hashlib
from unittest.mock import Mock

import pytest
from clipsurge import llm
from GameplayAutomation.tools import (
    candidate_state as cs, clipsurge_edit as ce, head_shorts_editor as editor,
    longform_condenser as lc, moment_discovery as md, publication_gate as gate,
)


def screen(**overrides):
    return dict({"id": "clip__C00", "event": "combat", "score": 5,
                 "payoff_present": True, "what_happens": "Explosion at +17.5s"}, **overrides)


@pytest.mark.parametrize("rows", [
    [screen(payoff_present="false")], [screen(score=True)], [screen(score=11)],
    [screen(event="maybe")], [screen(id="another__C00")], [screen(), screen()],
    [screen(what_happens="")], [screen(), screen(id="another__C00")],
])
def test_bad_reply_retries_once_then_defers(rows):
    call = Mock(return_value={"results": rows})
    assert not editor.triage_candidates_batch([dict(id="C00", peak_sec=30)], game="Game", llm_call=call)
    assert call.call_count == 2


def test_missing_media_never_sends_degraded_request(tmp_path):
    call = Mock()
    assert not editor.triage_candidates_batch([dict(id="C00", peak_sec=30)], game="Game",
                video_path=tmp_path/"missing.mp4", source_duration=60, llm_call=call)
    call.assert_not_called()


def test_missing_then_partial_then_success_resumes_by_peak(tmp_path, monkeypatch):
    video = tmp_path/"source.mp4"
    video.write_bytes(b"fixture")
    directory = cs.directory_for(tmp_path, video)
    picks = [dict(id=f"C{i:02d}", peak_sec=20+i*10, local_score=2.) for i in range(3)]
    monkeypatch.setattr(md, "extract_or_load_signals", lambda *_: dict(total_duration=120, candidates=picks))
    monkeypatch.setattr(cs, "transcript", lambda *a, **kw: dict(key="test", model="local", segments=[]))
    monkeypatch.setattr(ce, "compute_baseline_sat", lambda *a: .5)
    monkeypatch.setattr(llm, "all_models_exhausted", lambda *_: False)
    monkeypatch.setenv("TRIAGE_MIN_SCORE", "5")
    triage = Mock(side_effect=[[], [], [screen(id="C00", score=1)], [],
                               [screen(id="C01")], [screen(id="C02", score=1)]])
    monkeypatch.setattr(editor, "triage_candidates_batch", triage)
    evaluate = Mock(side_effect=[dict(status="unavailable"),
        dict(status="ok", plan=dict(decision="APPROVE", segments=[[17, 35]], hook="An example hook",
                                    youtube_title="Title", youtube_description="", sfx_events=[]))])
    def run():
        return cs.run(video, "Game", directory, intake={}, use_llm=True, evaluate=evaluate, max_picks=2)
    assert run()["pending_candidates"] == 3
    assert run()["pending_candidates"] == 2
    evaluate.assert_not_called()
    assert run()["pending_candidates"] == 1
    assert run()["unrendered_shorts"] == 1
    assert cs.read_saved(directory, video)["candidates"][1]["plan"]["segments"] == [[17, 35]]
    run()
    assert triage.call_count == 6 and evaluate.call_count == 2


def test_review_handoff_requires_matching_hash(tmp_path):
    old = tmp_path/"01-edit.mp4"
    queued = tmp_path/"queue"/old.name
    queued.parent.mkdir()
    queued.write_bytes(b"edit")
    sha = hashlib.sha256(b"edit").hexdigest()
    c = dict(peak_sec=7, decision="APPROVE", plan={"segments": [[0, 20]]}, rendered_path=str(old), rendered_sha256=sha)
    data = dict(version=2, candidates=[c], inventory_count=1)
    q = {old.name: dict(approved_sha256=sha, status="queued", queued_path=str(queued))}
    assert cs.counts(data, verify_files=True) == (0, 1)
    assert cs.counts(data, verify_files=True, queue=q) == (0, 0)
    queued.write_bytes(b"changed")
    assert cs.counts(data, verify_files=True, queue=q) == (0, 1)
    assert cs.counts(dict(data, inventory_count=2), verify_files=True)[0]
    assert cs.counts(dict(data, offline=True), verify_files=True)[0]


def test_minute_retry_does_not_poison_daily_quota(monkeypatch, tmp_path):
    mid = "gemini-3.5-flash-lite"
    monkeypatch.setenv("LLM_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai/")
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setenv("LLM_MODEL_FALLBACK_CHAIN", mid)
    llm.reset_request_budget()
    response = Mock(status_code=429, text="RPM")
    response.json.return_value = {"error": {"message": "RPM", "retryDelay": "1s"}}
    post = Mock(return_value=response)
    monkeypatch.setattr(llm.httpx, "post", post)
    monkeypatch.setattr(llm.time, "sleep", lambda sec: None)
    path = tmp_path/"quota.json"
    result = llm.chat_json_with_meta("system", "user", chain_override=[mid], quota_path=path)
    assert result["status"] == "rate_limited" and post.call_count == 3
    assert "temperature" not in post.call_args.kwargs["json"]
    assert not llm.all_models_exhausted(quota_path=path)
    assert not llm._is_model_blocked_rpd(mid, path)
    llm.reset_request_budget()


def test_offline_disables_provider_and_transfer(monkeypatch, tmp_path):
    monkeypatch.setenv("CLIPSURGE_OFFLINE", "1")
    monkeypatch.setenv("LLM_API_KEY", "fake")
    assert not llm.provider("vision")
    assert not gate.transfer_allowed(tmp_path/"missing")


def test_hold_is_shared_across_workers(monkeypatch, tmp_path):
    monkeypatch.setenv("CLIPSURGE_QUOTA_MARKER", str(tmp_path/"test.quota"))
    gate.hold_quota()
    assert not gate.transfer_allowed(tmp_path/"missing")


def test_non_story_partial_screen_defers_instead_of_using_local_scores():
    result = lc.evaluate_watchability([(0., 1200.)], 1500,
        [dict(peak_sec=i, local_score=2) for i in range(10)], require_triage=True)
    assert result["missing_triage"] == 10 and result["hot_moments"] == 0
    assert result["decision"] == "DEFER"


def test_both_loudness_passes_have_same_beeps_gain_and_mix(monkeypatch):
    opts = dict(audio_count=2, mic_gain_db=12, beep_spans=[(1, 2)], duration_sec=12)
    graph = lc._premaster_graph(**opts)
    first = Mock(return_value=Mock(stderr=""))
    monkeypatch.setattr(lc.subprocess, "run", first)
    lc.measure_loudnorm_stats("test.mkv", mix_graph=graph)
    command = first.call_args.args[0]
    second = lc.build_master_audio_command("test.mkv", "out.wav", **opts)
    for cmd in [command, second]:
        assert cmd[cmd.index("-filter_complex")+1].startswith(graph+";[mix]loudnorm")
    assert "[0:a:1]" in graph and "12.0dB" in graph and "[beeps]" in graph
    assert command[command.index("-map")+1] == "[meter]"
    assert first.call_args.kwargs["check"] and "-vn" in command


def test_rescue_budget_survives_an_interruption(tmp_path, monkeypatch):
    video = tmp_path/"source.mp4"
    video.write_bytes(b"fixture")
    directory = cs.directory_for(tmp_path, video)
    picks = [dict(id=f"C{i:02d}", peak_sec=20+i*10, local_score=2.) for i in range(3)]
    monkeypatch.setattr(md, "extract_or_load_signals", lambda *_: dict(total_duration=120, candidates=picks))
    monkeypatch.setattr(cs, "transcript", lambda *a, **kw: dict(key="test", model="local", segments=[]))
    late_ids = []
    def rescan(batch, **kwargs):
        cid = batch[0]["id"]
        if kwargs.get("late"):
            late_ids.append(cid)
            if len(late_ids) == 1:
                return []
        return [screen(id=cid, score=4, payoff_present=False)]
    monkeypatch.setattr(editor, "triage_candidates_batch", rescan)
    for _ in range(2):
        result = cs.run(video, "Game", directory, intake={}, use_llm=True, evaluate=None)
    assert late_ids == ["C00", "C01", "C00"]
    assert [c["decision"] for c in result["candidates"]] == ["REVIEW", "REVIEW", "SCREENED_OUT"]


def test_single_track_screen_does_not_try_mic_or_coop_editor(tmp_path, monkeypatch):
    video = tmp_path/"source.mp4"
    video.write_bytes(b"fixture")
    picks = [dict(id="C00", peak_sec=20, local_score=2.)]
    monkeypatch.setattr(md, "extract_or_load_signals", lambda *_: dict(total_duration=120, candidates=picks,
                                                                       has_mic=False))
    monkeypatch.setattr(editor, "triage_candidates_batch", lambda *a, **kw: [screen(id="C00", score=7)])
    result = cs.run(video, "Game", cs.directory_for(tmp_path, video), intake=None, use_llm=True, evaluate=None)
    assert not result["shadowplay_2track"]
    assert result["candidates"][0]["decision"] == "SCORED"


def test_planner_rejects_dead_anchors_and_tail_intrusion():
    units = [dict(id=f"U{i}", index=i, start=i*4., end=i*4.+4, mic=1., game=1.) for i in range(7)]
    keep = [dict(u=u["id"], p=2) for u in units]
    for flag in ["black", "static", "downed"]:
        invalid = [dict(u, **{flag: i == 3}) for i, u in enumerate(units)]
        assert ce.fit_budget(invalid, keep, "U3", "U4") == []
    assert ce.fit_budget(units, keep, "U4", "U3") == []
    assert ce.fit_budget(units, keep, "U3", "U4")[-1]["id"] == "U4"
    assert ce.extend_tail([(0, 20)], [(0, 20.5, 22, "next")], game_rms=[(21, 1.)]) == [(0, 20)]


def test_fractional_audio_and_video_have_the_same_length():
    cmd = lc.build_segment_mkv_command("src", 1/60, 4.04, "out")
    graph = cmd[cmd.index("-filter_complex")+1]
    frames = round(4.04 * 60) - 1
    assert f"trim=end_frame={frames}" in graph
    assert graph.count(f"atrim=end_sample={frames*800},") == 2

