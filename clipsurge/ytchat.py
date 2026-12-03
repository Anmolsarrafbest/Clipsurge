# Copyright (c) 2026 unlimitedera. All Rights Reserved.
"""YouTube chat replay, fetched in parallel sections.

YouTube hands out a replay one small page at a time (about 5 seconds of a busy chat per request), so reading a
24 hour stream from start to end takes about two hours. Every request can say where in the video to read from, so the
video is split into sections that are read at the same time, each from its own start. Messages are kept only inside
their own section and duplicates are dropped by message id, so the sections join without gaps or repeats.
Each finished section is saved; a stopped job continues with the sections still missing.
The result is written in the same line format yt-dlp uses (chat.live_chat.json)."""
import json, threading, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

WORKERS = 8
SECTION = 20 * 60          # seconds per section

def _msg_id(action):
    for a in (action.get("replayChatItemAction") or {}).get("actions", []):
        item = (a.get("addChatItemAction") or {}).get("item") or {}
        for v in item.values():
            if isinstance(v, dict) and v.get("id"): return v["id"]
    return None

class _Session:
    def __init__(self, video_id):
        import yt_dlp
        from yt_dlp.utils import try_get
        self.y = yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True})
        ie = self.y.get_info_extractor("Youtube"); ie._downloader = self.y
        page = ie._download_webpage(f"https://www.youtube.com/watch?v={video_id}", video_id, note=False)
        data = ie.extract_yt_initial_data(video_id, page); cfg = ie.extract_ytcfg(video_id, page)
        cont = try_get(data, lambda x: x["contents"]["twoColumnWatchNextResults"]["conversationBar"]["liveChatRenderer"]["continuations"][0]["reloadContinuationData"]["continuation"])
        if not cont: raise RuntimeError("this video has no chat replay")
        cp = ie.extract_yt_initial_data(video_id, ie._download_webpage("https://www.youtube.com/live_chat_replay?continuation=" + cont, video_id, note=False))
        lcc = cp["continuationContents"]["liveChatContinuation"]
        # the second view is "all messages" (the first is "top chat", which YouTube filters)
        self.start = try_get(lcc, lambda x: x["header"]["liveChatHeaderRenderer"]["viewSelector"]["sortFilterSubMenuRenderer"]["subMenuItems"][1]["continuation"]["reloadContinuationData"]["continuation"]) or cont
        self.ctx = cfg["INNERTUBE_CONTEXT"]
        self.url = "https://www.youtube.com/youtubei/v1/live_chat/get_live_chat_replay?key=" + cfg["INNERTUBE_API_KEY"]
        vd = try_get(self.ctx, lambda x: x["client"]["visitorData"], str)
        self.hdr = ie.generate_api_headers(ytcfg=cfg, visitor_data=vd); self.hdr["content-type"] = "application/json"
        self.try_get = try_get

    def page(self, cont, off_ms):
        from yt_dlp.networking import Request
        body = json.dumps({"context": self.ctx, "continuation": cont, "currentPlayerState": {"playerOffsetMs": str(max(0, int(off_ms)))}}).encode()
        wait = 1.0
        for attempt in range(6):
            try:
                d = json.loads(self.y.urlopen(Request(self.url, data=body, headers=self.hdr)).read())
                lcc = (d.get("continuationContents") or {}).get("liveChatContinuation") or {}
                nxt = self.try_get(lcc, lambda x: x["continuations"][0]["liveChatReplayContinuationData"]["continuation"])
                return lcc.get("actions", []), nxt
            except Exception:
                if attempt == 5: raise
                time.sleep(wait); wait *= 2          # back off when YouTube is busy or limits the rate
        return [], None

def download(video_id, duration, out_file, log=print, prog=None, cancel=None, sections=None):
    """Write the chat replay of [0, duration) (or only `sections`, a list of (start, end) seconds) to out_file."""
    out_file = Path(out_file); pdir = out_file.parent / "chat_parts"; pdir.mkdir(exist_ok=True)
    s = _Session(video_id)
    if sections is None:
        sections = [(a, min(duration, a + SECTION)) for a in range(0, int(duration) + 1, SECTION)]
    todo = [(a, b) for a, b in sections if not (pdir / f"{int(a)}_{int(b)}.jsonl").exists()]
    total = sum(b - a for a, b in sections); done = {"t": total - sum(b - a for a, b in todo)}; lock = threading.Lock()
    log(f"Chat replay: reading {len(sections)} parts, {min(WORKERS, max(1, len(todo)))} at a time" + (f" ({len(sections) - len(todo)} already read)" if len(todo) < len(sections) else ""))

    def one(sec):
        a, b = sec; a_ms, b_ms = a * 1000, b * 1000
        seen, lines, cont, at, last = set(), [], s.start, a_ms, -1
        while cont:
            if cancel and cancel(): return
            acts, cont = s.page(cont, at)
            offs = []
            for act in acts:
                r = act.get("replayChatItemAction")
                if not r: continue
                o = int(r.get("videoOffsetTimeMsec", -1)); offs.append(o)
                if not (a_ms <= o < b_ms): continue
                k = _msg_id(act) or json.dumps(act, sort_keys=True)[:200]
                if k in seen: continue
                seen.add(k); lines.append((o, json.dumps(act, ensure_ascii=False)))
            if not offs: break
            top = max(offs)
            if top >= b_ms: break
            if top <= last: at = last + 5000           # stuck on the same page: step forward
            else: at = max(a_ms, top - 5000)            # 5 s of overlap, as YouTube's own player asks
            with lock: done["t"] += max(0, min(b_ms, top) - max(a_ms, last if last > 0 else a_ms)) / 1000
            last = max(last, top)
            if prog: prog(min(0.99, done["t"] / max(1.0, total)))
        lines.sort()
        tmp = pdir / f"{int(a)}_{int(b)}.tmp"; tmp.write_text("\n".join(l for _, l in lines) + ("\n" if lines else ""), "utf-8")
        tmp.replace(pdir / f"{int(a)}_{int(b)}.jsonl")

    with ThreadPoolExecutor(WORKERS) as ex:
        list(ex.map(one, todo))
    if cancel and cancel(): return None
    with open(out_file, "w", encoding="utf-8") as f:            # join the sections in time order
        for a, b in sorted(sections):
            f.write((pdir / f"{int(a)}_{int(b)}.jsonl").read_text("utf-8"))
    return out_file
