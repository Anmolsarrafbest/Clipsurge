# Copyright (c) 2026 unlimitedera. All Rights Reserved.
"""Does the Twitch chat signal point at moments viewers clipped? AUC of chat score at clip moments vs random moments."""
import json, sys, time, urllib.request, random
import numpy as np
sys.path.insert(0, "F:/Cliptastic")
from clipsurge import extras
OUT = "C:/Users/omar-/AppData/Local/hermes/cache/scratch/chat_eval.json"
def gql(q):
    req = urllib.request.Request("https://gql.twitch.tv/gql", data=json.dumps({"query": q}).encode(), headers={"Client-Id": extras.TWITCH_CID, "Content-Type": "application/json", "User-Agent": "Mozilla/5.0"})
    return json.loads(urllib.request.urlopen(req, timeout=20).read())
res = {}
for login in ("shroud", "summit1g", "lirik", "timthetatman", "moonmoon"):
    r = gql('query{user(login:"%s"){clips(first:100,criteria:{period:LAST_WEEK,sort:VIEWS_DESC}){edges{node{viewCount videoOffsetSeconds durationSeconds video{id lengthSeconds}}}}}}' % login)
    cl = [e["node"] for e in r["data"]["user"]["clips"]["edges"] if e["node"].get("video") and e["node"].get("videoOffsetSeconds") is not None]
    byv = {}
    for c in cl: byv.setdefault(c["video"]["id"], []).append(c)
    vid, cs = max(byv.items(), key=lambda kv: len(kv[1])); dur = int(cs[0]["video"]["lengthSeconds"])
    t = time.time(); log = []
    z = extras.chat_signal(f"https://www.twitch.tv/videos/{vid}", "C:/Users/omar-/AppData/Local/hermes/cache/scratch/chat", dur, log.append)
    if z is None: print(login, "no chat", log); continue
    def score(off, d):                               # strongest chat in the clip and the 20 s after it (chat reacts late)
        a, b = int(off), int(min(len(z) - 1, off + d + 20)); return float(z[a:b + 1].max())
    pos = [score(c["videoOffsetSeconds"], c.get("durationSeconds") or 30) for c in cs]
    rnd = random.Random(1); neg = []
    clipped = [(c["videoOffsetSeconds"] - 60, c["videoOffsetSeconds"] + 90) for c in cs]
    while len(neg) < 400:
        o = rnd.uniform(0, dur - 60)
        if any(a <= o <= b for a, b in clipped): continue
        neg.append(score(o, 30))
    auc = np.mean([1.0 if p > n else 0.5 if p == n else 0.0 for p in pos for n in neg])
    res[login] = {"vod": vid, "hours": round(dur / 3600, 1), "clips": len(cs), "auc": round(float(auc), 3), "secs": round(time.time() - t), "log": log}
    print(login, res[login]); sys.stdout.flush()
    json.dump(res, open(OUT, "w"), indent=1)
aucs = [v["auc"] for v in res.values()]
print("mean AUC", round(float(np.mean(aucs)), 3), "(0.5 = no better than chance)")
