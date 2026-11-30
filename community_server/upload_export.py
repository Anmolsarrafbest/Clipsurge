# Copyright (c) 2026 unlimitedera. All Rights Reserved.
"""Upload the anonymous export you saved earlier to your own community server.
    python -m community_server.upload_export  clipsurge-learning-shareable-2026-12-01.json  https://your-server.example  [--dry-run]
The file comes from Clipsurge, Settings, AI and agents, Learning, "Export for my server". It holds numbers only (no videos, text, titles or names)."""
import json, sys
import httpx

def main(argv):
    if len(argv) < 2: print(__doc__); return 2
    path, server = argv[0], argv[1].rstrip("/"); dry = "--dry-run" in argv
    try: b = json.load(open(path, encoding="utf-8"))
    except Exception: print("Could not read that file. Use the file from 'Export for my server'."); return 2
    if b.get("app") != "Clipsurge" or b.get("kind") != "shareable": print("This is not an anonymous export from Clipsurge (use 'Export for my server')."); return 2
    recs = b["records"]; print(f"{len(recs)} records, schema {b['schema']}, to {server}" + ("  (dry run, nothing sent)" if dry else ""))
    if dry: return 0
    sent = rej = 0
    for i in range(0, len(recs), 400):
        r = httpx.post(server + "/v1/contribute", json={"schema": b["schema"], "features": b["features"], "owner": b["owner"], "records": recs[i:i + 400]}, timeout=60)
        r.raise_for_status(); j = r.json(); sent += j.get("accepted", 0); rej += j.get("rejected", 0); print(f"  {min(i + 400, len(recs))}/{len(recs)}", flush=True)
    print(f"done: {sent} accepted, {rej} rejected"); return 0

if __name__ == "__main__": sys.exit(main(sys.argv[1:]))
