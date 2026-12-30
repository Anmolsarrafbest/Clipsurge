# Copyright (c) 2026 unlimitedera. All Rights Reserved.
"""Tests must give the same answer whatever is running on this PC: no connected AI model, no personal learning, no web, no saved
competitor data. They also must never touch the real learning folder, so it is pointed at a temporary one before anything is imported."""
import os, tempfile
from pathlib import Path
_scratch = Path(__file__).resolve().parents[1] / "data" / "test-artifacts"
_scratch.mkdir(parents=True, exist_ok=True)
tempfile.tempdir = str(_scratch)
os.environ["CLIPSURGE_LEARN_DIR"] = tempfile.mkdtemp(prefix="clipsurge_test_learn_")
import pytest
from clipsurge import analyze, learn, llm, competitors, comptext, workload

@pytest.fixture(autouse=True)
def _isolated(monkeypatch, tmp_path):
    import sys
    if "run_gameplay" in sys.modules:
        monkeypatch.setattr(sys.modules["run_gameplay"], "read_channel_uploads", lambda: {})
    monkeypatch.setenv("MAX_SHORTS_PER_DAY", "1")
    monkeypatch.setenv("HEAD_SHORTS_EDITOR_LLM", "false")
    monkeypatch.setenv("VISUAL_REVIEW_MODE", "api")
    monkeypatch.setenv("LLM_API_KEY", "")
    monkeypatch.delenv("LLM_MODEL_FALLBACK_CHAIN", raising=False)
    monkeypatch.setattr(analyze, "_llm_rate", lambda *a, **k: {})
    monkeypatch.setattr(learn, "apply", lambda *a, **k: None)
    monkeypatch.setattr(llm, "model_id", lambda role="rating": None)
    monkeypatch.setattr(llm, "QUOTA_FILE", tmp_path / "llm_quota.json")
    monkeypatch.setattr(workload, "LOCK_PATH", tmp_path / "media-worker.lock")
    monkeypatch.setattr(competitors, "DB", tmp_path / "competitors.json")
    monkeypatch.setattr(comptext, "STORE", tmp_path / "competitor_text.json"); monkeypatch.setattr(comptext, "MODEL", tmp_path / "competitor_text_model.json")
    comptext._mcache["t"] = 0
