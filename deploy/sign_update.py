# Copyright (c) 2026 unlimitedera. All Rights Reserved.
"""Publish a signed update. Clipsurge installs only update to commits published this way.

    .venv\\Scripts\\python.exe deploy\\sign_update.py --init        once: makes the signing key (prints the public key for updater.py)
    .venv\\Scripts\\python.exe deploy\\sign_update.py                sign the pushed HEAD of main and publish it as a GitHub release
    .venv\\Scripts\\python.exe deploy\\sign_update.py --dry-run      build and check the manifest, publish nothing

The private key lives in  %USERPROFILE%\\.clipsurge-signing\\update_signing.key  and must never be committed or shared.
BACK IT UP somewhere safe and offline. Without it no new update can be published to existing installs.

Before signing, the script downloads GitHub's own zip of the commit (exactly what installs will download), hashes every
file, and checks that it matches `git archive` of the same commit. Any difference stops it."""
import base64, hashlib, io, json, os, subprocess, sys, tempfile, time, zipfile
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent; sys.path.insert(0, str(ROOT))
REPO = "unlimitedera/Clipsurge"
KEYF = Path.home() / ".clipsurge-signing" / "update_signing.key"

def git(*a):
    r = subprocess.run(["git", "-c", "core.autocrlf=false", *a], cwd=str(ROOT), capture_output=True)
    if r.returncode: sys.exit("git " + " ".join(a) + " failed: " + r.stderr.decode(errors="replace")[-300:])
    return r.stdout

def token():
    out = subprocess.run(["git", "credential", "fill"], input=b"protocol=https\nhost=github.com\n\n", capture_output=True).stdout.decode()
    return next((l.split("=", 1)[1] for l in out.splitlines() if l.startswith("password=")), "")

def http():
    import httpx
    from clipsurge import netssl
    return httpx.Client(verify=netssl.context(), follow_redirects=True, timeout=120,
                        headers={"Authorization": "Bearer " + token(), "Accept": "application/vnd.github+json", "User-Agent": "clipsurge-signer"})

def hashes_of_zip(data):
    out = {}
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        names = [n for n in z.namelist() if not n.endswith("/")]
        top = names[0].split("/")[0] + "/"
        for n in names:
            if not n.startswith(top): sys.exit("unexpected zip layout")
            out[n[len(top):]] = hashlib.sha256(z.read(n)).hexdigest()
    return out

def main():
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives import serialization
    if "--init" in sys.argv:
        if KEYF.exists(): sys.exit(f"A key already exists at {KEYF}. Delete it yourself first if you really want a new one (existing installs would stop updating).")
        KEYF.parent.mkdir(parents=True, exist_ok=True)
        k = Ed25519PrivateKey.generate()
        KEYF.write_bytes(base64.b64encode(k.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption())))
        pub = base64.b64encode(k.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode()
        print("Private key saved to", KEYF, "- back it up offline.\nPUBKEY =", pub); return
    if not KEYF.exists(): sys.exit("No signing key. Run with --init first.")
    key = Ed25519PrivateKey.from_private_bytes(base64.b64decode(KEYF.read_bytes()))
    pub = base64.b64encode(key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)).decode()
    from clipsurge import updater
    if updater.PUBKEY != pub: sys.exit("clipsurge/updater.py has a different PUBKEY than this signing key. Installs would reject the update.")
    sha = git("rev-parse", "HEAD").decode().strip()
    git("fetch", "-q", "origin", "main")
    if subprocess.run(["git", "merge-base", "--is-ancestor", sha, "origin/main"], cwd=str(ROOT)).returncode:
        sys.exit("HEAD is not pushed to origin/main yet. Push first.")
    if git("status", "--porcelain", "--untracked-files=no").strip(): print("note: you have uncommitted changes; they are NOT part of this update")
    c = http()
    print("downloading GitHub's zip of", sha[:7])
    gh = hashes_of_zip(c.get(f"https://github.com/{REPO}/archive/{sha}.zip").content)
    local = hashes_of_zip(git("archive", "--format=zip", "--prefix=x/", sha))
    if gh != local:
        diff = sorted(set(gh) ^ set(local)) + sorted(k for k in set(gh) & set(local) if gh[k] != local[k])
        sys.exit(f"GitHub's zip differs from git archive in {len(diff)} files, e.g. {diff[:3]}. Not signing.")
    note = git("log", "-1", "--format=%s", sha).decode().strip()
    m = {"app": "Clipsurge", "sha": sha, "date": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "note": note[:300], "files": gh}
    m["sig"] = base64.b64encode(key.sign(updater._canon(m))).decode()
    updater.verify_manifest(m, pub)                                   # the same check installs run
    with tempfile.TemporaryDirectory() as td:                         # and the file check, on GitHub's own zip
        with zipfile.ZipFile(io.BytesIO(c.get(f"https://github.com/{REPO}/archive/{sha}.zip").content)) as z: z.extractall(td)
        updater.check_tree(next(Path(td).iterdir()), m)
    print(f"manifest ok: {len(gh)} files, signature verified")
    if "--dry-run" in sys.argv: return
    tag = "u-" + time.strftime("%Y%m%d-%H%M", time.gmtime()) + "-" + sha[:7]
    body = f"Signed update {sha[:7]}.\n\n{note}\n\nClipsurge checks this update's signature and every file before installing it."
    r = c.post(f"https://api.github.com/repos/{REPO}/releases", json={"tag_name": tag, "target_commitish": sha, "name": f"Update {time.strftime('%Y-%m-%d')} ({sha[:7]})", "body": body, "make_latest": "true"})
    if r.status_code >= 300: sys.exit(f"creating the release failed: {r.status_code} {r.text[:300]}")
    rel = r.json(); up = rel["upload_url"].split("{")[0]
    a = c.post(up, params={"name": updater.MANIFEST}, content=json.dumps(m).encode(), headers={"Content-Type": "application/json"})
    if a.status_code >= 300: sys.exit(f"uploading the manifest failed: {a.status_code} {a.text[:300]}")
    got = updater.latest_signed()                                     # read it back exactly like an install would
    print("published", rel["html_url"], "| installs now see", got["sha"][:7])

if __name__ == "__main__": main()
