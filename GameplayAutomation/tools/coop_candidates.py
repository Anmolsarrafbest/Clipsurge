"""Find two-speaker exchanges and stage editable co-op stories for review."""
from pathlib import Path
import json
import re

if __package__:
    from . import voice_analysis
else:
    import voice_analysis


def group_speaker_turns(words, max_gap=0.45):
    """Collapse word tuples `(start, end, speaker, token)` into compact speaker turns."""
    turns = []
    for raw in sorted(words):
        start, end, speaker, token = float(raw[0]), float(raw[1]), str(raw[2]), str(raw[3]).strip()
        if not token:
            continue
        if turns and turns[-1]["speaker"] == speaker and start - turns[-1]["end"] <= max_gap:
            turns[-1]["end"] = max(turns[-1]["end"], end)
            turns[-1]["text"] = f"{turns[-1]['text']} {token}".strip()
        else:
            turns.append({"start": round(start, 3), "end": round(end, 3), "speaker": speaker, "text": token})
    return turns


def exchanges(words):
    """Score reactions and turns, never loudness. Keep the payoff at the end."""
    words = sorted(words)
    ranked = []
    for i, (a, b, speaker, token) in enumerate(words):
        if i + 1 < len(words) and words[i + 1][0] < b + 0.45:
            continue
        block = []
        for j in range(i, -1, -1):
            if b - words[j][0] > 26 or (block and block[-1][0] - words[j][1] > 3.5):
                break
            block.append(words[j])
        block.reverse()
        if not block or b - block[0][0] < 17:
            continue
        switches = sum(x[2] != y[2] for x, y in zip(block, block[1:]))
        if switches < 2:
            continue
        text = " ".join(w[3] for w in block)
        jokes = re.findall(r"[?!]|भाई|अरे|यार|क्या|कैसे|क्यों|कौन|bhai|kya|kaise|yaar", text, re.I)
        score = min(10, switches) * 3 + min(len(jokes), 8) * 2 + int("!" in token) * 3
        ranked.append(dict(start=max(0, block[0][0] - 1), end=b + 0.75, score=score, words=block))
    picks = []
    for story in sorted(ranked, key=lambda x: -x["score"]):
        if all(story["start"] >= p["end"] or story["end"] <= p["start"] for p in picks):
            picks.append(story)
    return picks


def stage(source, game, tracks, directory, *, use_llm=False, review_dir=None):
    """The editor supplies Roman captions, mutes and active-player framing before approval."""
    directory.mkdir(exist_ok=True, parents=True)
    dest = directory / "candidates.json"
    if dest.exists():
        return
    data = dict(game=game, source=str(source), reviewed=False)
    if not tracks:
        data["hold"] = "Identify isolated mic and friend streams or supply reviewed dialogue."
    else:
        if 0 in tracks.values():
            raise ValueError("The default gameplay stream must not be analyzed as a mic")
        words = voice_analysis.transcribe(source, tracks)
        picks = exchanges(words)
        if use_llm and picks:
            if __package__:
                from . import head_shorts_editor
            else:
                import head_shorts_editor
            for idx, pick in enumerate(picks):
                turns = group_speaker_turns(pick["words"])
                clip_id = f"{Path(source).stem}-{int(pick['start'])}-{idx}"
                ev = head_shorts_editor.evaluate_candidate(
                    mode="coop_hindi",
                    game=game,
                    transcript_segments=turns,
                    video_path=Path(source) if Path(source).is_file() else None,
                    window_start=pick["start"],
                    window_end=pick["end"],
                    clip_id=clip_id,
                    review_dir=review_dir,
                )
                pick["turns"] = turns
                if ev.get("status") == "ok":
                    pick["editorial"] = ev["result"]
                else:
                    pick["editorial"] = {
                        "status": ev.get("status"),
                        "reason": ev.get("reason"),
                        **({"bundle_dir": ev["bundle_dir"]} if ev.get("bundle_dir") else {}),
                    }
        data.update(isolated=tracks, candidates=picks)
    tmp = dest.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), "utf8")
    tmp.replace(dest)
