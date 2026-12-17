# Copyright (c) 2026 unlimitedera. All Rights Reserved.
import io
import json

from clipsurge import genshin_roster as module


def test_refresh_and_reuse(monkeypatch, tmp_path):
    monkeypatch.setattr(module, "DATA", tmp_path)
    calls = []
    def fetch(url, timeout):
        calls.append(url)
        return io.BytesIO(json.dumps({"results": [{
            "version": "7.3.0",
            "releaseNotes": "[New Characters] Anastasya, Danica [New Areas] Example",
        }]}).encode())
    monkeypatch.setattr(module, "urlopen", fetch)
    for _ in range(2):
        assert {"Sandrone", "Odette", "Mitya", "Anastasya", "Danica"} <= module.roster()
    assert calls == [module.LOOKUP]


def test_offline_and_safe_title(monkeypatch, tmp_path):
    monkeypatch.setattr(module, "DATA", tmp_path)
    def offline(*args, **kwargs):
        raise OSError("offline")
    monkeypatch.setattr(module, "urlopen", offline)
    names = module.roster()
    assert module.named_title(["Sandrone"], names, "story-or-event").startswith("Sandrone")
    assert module.named_title(["Sandrones"], names, "story-or-event") is None
    assert module.named_title(["Sandrone", "Odette"], names, "story-or-event") is None
