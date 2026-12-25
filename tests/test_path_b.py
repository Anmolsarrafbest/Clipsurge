import json
from concurrent.futures import ThreadPoolExecutor
import pytest
from GameplayAutomation.tools import (shorts_editor as editor, publication_gate as gate, funny_intro,
    voice_analysis, content_modes, hinglish_captions, away_out_queue as queue)


def test_only_joint_silence_removed_and_impacts_preserved():
    intervals = editor.compress(0,6,[(0,1),(1.3,2),(1.8,3),(5,6)],[(4,4.5)])
    assert len(intervals)==3
    assert intervals[0][1]==pytest.approx(3+4/60)
    assert intervals[1][0]<4<4.5<intervals[1][1]
    assert max(b-a for a,b in editor.pace([(0,18.7)]))<=5.5


def test_cliffhanger_and_voice_boundaries():
    assert funny_intro.opening(None,None)==[]
    assert funny_intro.opening(2,8,enabled=True)==[(2,4)]
    with pytest.raises(ValueError):
        funny_intro.opening(2,2.5,enabled=True)
    for tracks in ({"game":0},{"mic":0,"friend":0}):
        with pytest.raises(ValueError):
            voice_analysis.transcribe("unused",tracks)
    for n in range(2,33):
        chunks = hinglish_captions.chunks("bhai "*n)
        assert all(2<=len(s.split())<=4 for s in chunks)


def test_slot_is_shared_and_atomic(tmp_path):
    f = tmp_path/"a.mp4"
    f.write_bytes(b"one")
    def attempt(i):
        try:
            gate.claim(f,["desktop","coop","nightly"][i],tmp_path,limit=1)
            return True
        except gate.Held:
            return False
    with ThreadPoolExecutor(3) as pool:
        assert sum(pool.map(attempt,range(3)))==1
    assert not gate.available("nightly",tmp_path,limit=1)


def test_priority_and_legacy_hold(tmp_path):
    (tmp_path/"away-out-queue.json").write_text(json.dumps({"clip":{"date":gate.today(),"status":"queued"}}))
    assert not gate.available("nightly",tmp_path,limit=1)
    assert not queue.approved(tmp_path/"a.mp4",{})
    assert gate.available("coop",tmp_path,limit=1)


def test_strict_profile():
    video = dict(codec_type="video",width=1080,height=1920,avg_frame_rate="60/1",duration=24)
    data = dict(format=dict(tags=dict(comment="path-b-v1 coop_hindi"),duration=24),
                streams=[video,dict(codec_type="audio",duration=24)])
    assert content_modes.validate(data,content_modes.COOP)==24
    with pytest.raises(ValueError):
        content_modes.validate(data,content_modes.SOLO)
    video["avg_frame_rate"]="30/1"
    with pytest.raises(ValueError):
        content_modes.validate(data,content_modes.COOP)


def test_exchange_selection_skips_monologues():
    from GameplayAutomation.tools.coop_candidates import exchanges
    words = [(i,i+.4,"mic" if i%2 else "friend","bhai!") for i in range(44)]
    picks = exchanges(words)
    assert picks and all(18<=r["end"]-r["start"]<=28 for r in picks)
    assert not exchanges([(a,b,"mic",w) for a,b,_,w in words])
