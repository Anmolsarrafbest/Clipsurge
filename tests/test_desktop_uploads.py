# Copyright (c) 2026 unlimitedera. All Rights Reserved.
"""Regression coverage for desktop uploads and linked source reuse."""
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
import json
import os
from pathlib import Path

from fastapi import UploadFile
import pytest

from clipsurge import analyze, jobs


@pytest.fixture
def desktop(tmp_path, monkeypatch):
    from clipsurge import server

    monkeypatch.setattr(server, "DATA", tmp_path)
    monkeypatch.setattr(server, "JOBS", tmp_path)
    monkeypatch.setattr(jobs, "JOBS", tmp_path)
    monkeypatch.setattr(server.projects, "get", lambda pid: {"id": pid})
    monkeypatch.setattr(analyze, "probe", lambda path: {"duration": 60})

    def create(source, opts, project):
        path = Path(source)
        assert path.is_file()
        assert list(path.parent.iterdir()) == [path]
        return {"id": path.parent.name, "source": source, "project": project}

    monkeypatch.setattr(jobs, "create", create)
    return server


def upload(data, name="match.mp4"):
    return UploadFile(filename=name, file=BytesIO(data))


def test_same_name_across_projects_and_single_job(desktop, tmp_path):
    old = tmp_path / "uploads" / "match.mp4"
    old.parent.mkdir()
    old.write_bytes(b"legacy")
    first = desktop.upload_videos("first", [upload(b"A"), upload(b"B")])
    second = desktop.new_job(url="", project="second", file=upload(b"C"))
    sources = [Path(item["source"]) for item in [*first, second]]
    assert {path.name for path in sources} == {"match.mp4"}
    assert [path.read_bytes() for path in sources] == [b"A", b"B", b"C"]
    assert old.read_bytes() == b"legacy"
    job = tmp_path / "first-job"
    job.mkdir()
    path, title, _ = analyze.ingest(str(sources[0]), job, print)
    assert title == "match"
    assert analyze.ingest(str(path), job, print)[0].read_bytes() == b"A"


def test_simultaneous_uploads_keep_their_own_bytes(desktop):
    def submit(payload):
        result = desktop.new_job(url="", project="inbox", file=upload(payload))
        return Path(result["source"])

    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = pool.map(submit, [b"first", b"second"])
    assert first != second
    assert (first.read_bytes(), second.read_bytes()) == (b"first", b"second")


def test_failed_copy_leaves_no_job_or_partial_file(desktop, tmp_path, monkeypatch):
    def interrupted(reader, writer):
        writer.write(b"partial")
        raise OSError("interrupted")

    monkeypatch.setattr(desktop.shutil, "copyfileobj", interrupted)
    monkeypatch.setattr(jobs, "create", lambda *args: pytest.fail("queued incomplete upload"))
    with pytest.raises(OSError, match="interrupted"):
        desktop.upload_videos("inbox", [upload(b"content")])
    assert not list((tmp_path / "uploads").iterdir())


def test_replacement_blocks_stale_analysis_and_render(desktop, tmp_path):
    source = tmp_path / "match.mp4"
    source.write_bytes(b"old")
    folder = tmp_path / "job1"
    folder.mkdir()
    analyze.ingest(str(source), folder, print)
    (folder / "job.json").write_text(json.dumps({"video": str(source)}))
    (folder / "transcript.json").write_text('{"language":"en", "words":[], "segments":[]}')
    assert analyze.transcribe(source, folder, print)["language"] == "en"
    assert jobs._ensure_source("job1", None, print) == source
    source.write_bytes(b"new video")
    with pytest.raises(RuntimeError, match="linked video changed"):
        analyze.ingest(str(source), folder, print)
    with pytest.raises(RuntimeError, match="linked video changed"):
        analyze.transcribe(source, folder, print)
    with pytest.raises(RuntimeError, match="linked video changed"):
        jobs._ensure_source("job1", None, print)
    with pytest.raises(desktop.HTTPException) as error:
        desktop.source_video("job1")
    assert error.value.status_code == 409


def test_legacy_reference_flags_later_writes(tmp_path):
    source = tmp_path / "old.mp4"
    source.write_bytes(b"old")
    reference = tmp_path / "source_ref.json"
    reference.write_text(json.dumps({"path": str(source)}))
    assert analyze.checked_source(tmp_path) == source
    newer = reference.stat().st_mtime + 2
    os.utime(source, (newer, newer))
    with pytest.raises(RuntimeError, match="linked video changed"):
        analyze.checked_source(tmp_path)


@pytest.mark.parametrize("name", ["ad-match.mp4", "brand-match.mp4"])
def test_brand_import_cannot_overwrite_legacy_job(desktop, tmp_path, monkeypatch, name):
    from clipsurge import brand

    old = tmp_path / "uploads" / name
    old.parent.mkdir()
    old.write_bytes(b"original")
    if name.startswith("ad-"):
        monkeypatch.setattr(brand, "add_ad", lambda path, label: path.read_bytes())
        result = desktop.brand_ad(upload(b"advert"))
    else:
        monkeypatch.setattr(brand, "set_bumper", lambda which, path: path.read_bytes())
        result = desktop.brand_bumper("intro", upload(b"advert"))
    assert result == b"advert"
    assert old.read_bytes() == b"original"
    assert list(old.parent.iterdir()) == [old]
