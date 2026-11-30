# Copyright (c) 2026 unlimitedera. All Rights Reserved.
"""Tests must give the same answer whatever is running on this PC: no connected AI model, no personal learning, no web.
They also must never touch the real learning folder, so it is pointed at a temporary one before anything is imported."""
import os, tempfile
os.environ["CLIPSURGE_LEARN_DIR"] = tempfile.mkdtemp(prefix="clipsurge_test_learn_")
import pytest
from clipsurge import analyze, learn, llm

@pytest.fixture(autouse=True)
def _no_ai_model_no_learning(monkeypatch):
    monkeypatch.setattr(analyze, "_llm_rate", lambda *a, **k: {})
    monkeypatch.setattr(learn, "apply", lambda *a, **k: None)
    monkeypatch.setattr(llm, "model_id", lambda role="rating": None)
