from datetime import date
from GameplayAutomation.tools import queued_videos as queue


def test_queue_forecast(tmp_path):
    def video(kind, name):
        path = tmp_path / "Game" / kind / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
        return path

    def short(name, **kw):
        return dict(short_profile="path-b-v1",status="awaiting-upload", reel=str(video("Shorts", name)), **kw)

    full = video("Long Videos", "edit.mp4")
    state = {
        "_meta": {"shorts_by_date": {"2026-01-01": 3}, "delta_footage": {"fp": {}}},
        "raw": dict(source_path=str(video("Saved Footage", "raw.mp4")), youtube_id="done",
                    fingerprint="fp", edit_digest="ok", full_gameplay_export=dict(session_edit=True, path=str(full))),
        "done": short("done.mp4", youtube_id="published"),
        "skip": short("skip.mp4"),
        "saved": dict(status="awaiting-upload", reel=str(video("Saved Footage", "fight.mp4"))),
        "later": short("later.mp4", not_before_date="2026-01-04"),
        **{str(n): short(f"{n}.mp4", experiment="trial") for n in range(3)},
    }
    cfg = dict(upload_edited_highlights=True, delta_weekly_highlights=True, delta_saved_footage=True)
    entries = queue.plan(state, cfg, tmp_path, date(2026, 1, 1), lambda k, r: k == "skip",
                         lambda k, r: 1, lambda *args: False)
    assert {p.name: d for d, p in entries} == {
        "edit.mp4": "2026-01-01", "later.mp4": "2026-01-04",
        "0.mp4": "2026-01-02", "1.mp4": "2026-01-03", "2.mp4": "2026-01-05"}


def test_same_name_and_safe_refresh(tmp_path):
    sources = [tmp_path / label / "same.mp4" for label in ("A", "B")]
    for src in sources:
        src.parent.mkdir()
        src.write_bytes(b"original")
    day = "2026-01-01"
    folder = tmp_path / "Queued Videos" / day
    entries = [(day, src) for src in sources]
    for _ in range(2):
        queue.sync(tmp_path, tmp_path, entries)
        assert len(list(folder.rglob("*.mp4"))) == 2
        for src in sources:
            assert (folder / src.parent.name / src.name).samefile(src)
    private = folder / "A" / "same.mp4"
    private.unlink()
    private.write_bytes(b"personal")
    queue.sync(tmp_path, tmp_path, [])
    assert private.read_bytes() == b"personal"
    assert not (folder / "B").exists()
    assert all(src.read_bytes() == b"original" for src in sources)


def test_queue_titles_preserve_filenames(tmp_path):
    day = "2026-01-05"
    folder = tmp_path / "Queued Videos" / day
    entries = []
    for label in ("First", "Second"):
        src = tmp_path / "Game" / "Shorts" / label / "reel.mp4"
        src.parent.mkdir(parents=True)
        src.touch()
        (src.parent / "source.json").write_text('{"title":"' + label + ' | Game"}')
        entries.append((day, src))
    queue.sync(tmp_path, tmp_path, entries)
    page = (folder / "Queued Videos.html").read_text("utf-8")
    for _, src in entries:
        label = src.parent.name
        assert (folder / f"Short - {label} - Game" / src.name).samefile(src)
        assert f"{label} | Game" in page
    queue.sync(tmp_path, tmp_path, [])
    assert not folder.exists()
