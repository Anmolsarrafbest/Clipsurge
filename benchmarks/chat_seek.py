# Copyright (c) 2026 unlimitedera. All Rights Reserved.
"""Prototype: can a YouTube chat replay be read starting at any point (so sections can be fetched in parallel)?"""
import json, sys, time
import yt_dlp
from yt_dlp.utils import try_get
VID = sys.argv[1]
y = yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True})
ie = y.get_info_extractor("Youtube"); ie._downloader = y
page = ie._download_webpage(f"https://www.youtube.com/watch?v={VID}", VID)
data = ie.extract_yt_initial_data(VID, page); ytcfg = ie.extract_ytcfg(VID, page)
cont = try_get(data, lambda x: x["contents"]["twoColumnWatchNextResults"]["conversationBar"]["liveChatRenderer"]["continuations"][0]["reloadContinuationData"]["continuation"])
key = ytcfg["INNERTUBE_API_KEY"]; ctx = ytcfg["INNERTUBE_CONTEXT"]; vd = try_get(ctx, lambda x: x["client"]["visitorData"], str)
chat_page = ie._download_webpage("https://www.youtube.com/live_chat_replay?continuation=" + cont, VID)
cd = ie.extract_yt_initial_data(VID, chat_page)
lcc = cd["continuationContents"]["liveChatContinuation"]
allc = lcc["header"]["liveChatHeaderRenderer"]["viewSelector"]["sortFilterSubMenuRenderer"]["subMenuItems"][1]["continuation"]["reloadContinuationData"]["continuation"]
print("got unfiltered continuation", allc[:30])
url = "https://www.youtube.com/youtubei/v1/live_chat/get_live_chat_replay?key=" + key
hdr = ie.generate_api_headers(ytcfg=ytcfg, visitor_data=vd); hdr["content-type"] = "application/json"
from yt_dlp.networking import Request
def fetch(c, off_ms):
    body = json.dumps({"context": ctx, "continuation": c, "currentPlayerState": {"playerOffsetMs": str(off_ms)}}).encode()
    r = y.urlopen(Request(url, data=body, headers=hdr)).read()
    d = json.loads(r)["continuationContents"]["liveChatContinuation"]
    offs = [int(a["replayChatItemAction"]["videoOffsetTimeMsec"]) for a in d.get("actions", []) if "replayChatItemAction" in a]
    nxt = try_get(d, lambda x: x["continuations"][0]["liveChatReplayContinuationData"]["continuation"])
    return offs, nxt
def tryf(label, c, off):
    try:
        t = time.time(); offs, nxt = fetch(c, off)
        print(f"{label}: {len(offs)} msgs {min(offs)/3600000 if offs else -1:.3f}-{max(offs)/3600000 if offs else -1:.3f} h ({time.time()-t:.1f}s) next={bool(nxt)}")
        return offs, nxt
    except Exception as e:
        print(f"{label}: FAILED {e}"); return [], None
o0, n0 = tryf("start, offset 0", allc, 0)
o1, n1 = tryf("follow next from start", n0, max(o0) - 5000 if o0 else 0)
tryf("next token, jump to 10 h", n0, 36000000)
tryf("first token again, 10 h", allc, 36000000)
tryf("first token again, 20 h", allc, 72000000)
