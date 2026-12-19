# Copyright (c) 2026 unlimitedera. All Rights Reserved.
"""Update checker: compares this install with the newest SIGNED update on GitHub and can update itself.

Every update is a GitHub release with a `clipsurge-update.json` manifest: the commit, the SHA-256 of every file in it,
and an Ed25519 signature made with a private key that never leaves the author's computer (deploy/sign_update.py).
Zip installs only accept an update when the signature matches PUBKEY below and every downloaded file matches the
manifest (nothing missing, nothing extra, nothing changed). A hacked GitHub account alone cannot push code this way.
Zip installs remember their commit in `.version`. Git clones (developers) use `git pull --ff-only`.
Your data, secrets, .venv and tools folders are never touched."""
import hashlib, json, os, py_compile, shutil, subprocess, sys, tempfile, threading, time, urllib.request, zipfile
from pathlib import Path
from .config import ROOT

REPO = "unlimitedera/Clipsurge"
PUBKEY = "Okg+G3tRkaXNjpQ+R/HFCrIObWwflru44rzPfUWlozs="          # Ed25519 public key of the update signing key (base64)
MANIFEST = "clipsurge-update.json"
BRANCH = "main"
KEEP = {"data", "secrets", ".venv", "tools", ".git", "_demo", "__pycache__"}
VFILE = ROOT / ".version"
_cache = {"t": 0, "v": None}
_state = {"stage": "idle", "pct": 0, "error": "", "note": ""}
_lock = threading.Lock()

from . import netssl

def _get(url, timeout=15):
    req = urllib.request.Request(url, headers={"User-Agent": "Clipsurge-updater", "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=timeout, context=netssl.context()) as r:
        return r.read()

def _git(*a):
    return subprocess.run(["git", *a], cwd=str(ROOT), capture_output=True, text=True, timeout=120,
                          **__import__('clipsurge.osx', fromlist=['bg']).bg())

def _canon(m):
    return json.dumps({k: v for k, v in m.items() if k != "sig"}, sort_keys=True, separators=(",", ":")).encode()

def verify_manifest(m, pubkey=None):
    """Raises unless the manifest is signed by the update key."""
    import base64
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    if not isinstance(m, dict) or m.get("app") != "Clipsurge" or not isinstance(m.get("files"), dict) or not m.get("sha"):
        raise RuntimeError("The update description is not valid.")
    try: Ed25519PublicKey.from_public_bytes(base64.b64decode(pubkey or PUBKEY)).verify(base64.b64decode(m.get("sig", "")), _canon(m))
    except Exception: raise RuntimeError("The update's signature is not valid, so it was not installed.")
    return m

def tree_hashes(src):
    """{relative/path: sha256} for every file under src."""
    out = {}
    for p in sorted(Path(src).rglob("*")):
        if p.is_file(): out[p.relative_to(src).as_posix()] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out

def check_tree(src, m):
    """Raises unless the unpacked files are exactly the signed ones."""
    got, want = tree_hashes(src), m["files"]
    bad = sorted(set(got) ^ set(want)) + sorted(k for k in set(got) & set(want) if got[k] != want[k])
    if bad: raise RuntimeError(f"The downloaded update does not match its signed file list ({len(bad)} files, for example {bad[0]}). Nothing was changed.")

def latest_signed():
    """The newest signed update: the manifest of the latest GitHub release, checked against PUBKEY."""
    rel = json.loads(_get(f"https://api.github.com/repos/{REPO}/releases/latest"))
    a = next((x for x in rel.get("assets", []) if x.get("name") == MANIFEST), None)
    if not a: raise RuntimeError("The latest release has no signed update.")
    return verify_manifest(json.loads(_get(a["browser_download_url"], 60)))

def mode():
    return "git" if (ROOT / ".git").exists() else "zip"

def current():
    """(sha, date) of what is installed right now, or (None, None) when unknown."""
    try:
        if VFILE.exists():
            d = json.loads(VFILE.read_text("utf-8")); return d.get("sha"), d.get("date")
    except Exception: pass
    if mode() == "git":
        try:
            r = _git("log", "-1", "--format=%H|%cI")
            if r.returncode == 0 and "|" in r.stdout: return tuple(r.stdout.strip().split("|", 1))
        except Exception: pass
    return None, None

def check(force=False):
    """Returns what the page needs to show. Cached for 20 minutes; never raises."""
    with _lock:
        if not force and _cache["v"] and time.time() - _cache["t"] < 1200:
            return _cache["v"]
    cur, cdate = current()
    out = {"mode": mode(), "current": (cur or "")[:7], "current_date": cdate, "available": False,
           "latest": "", "latest_date": "", "message": "", "commits": [], "error": ""}
    try:
        if mode() == "git":
            L = json.loads(_get(f"https://api.github.com/repos/{REPO}/commits/{BRANCH}"))
            sha = L["sha"]; out.update(latest=sha[:7], full=sha, latest_date=L["commit"]["committer"]["date"],
                                        message=L["commit"]["message"].split("\n")[0])
        else:                                                         # zip installs only ever move to a signed update
            M = latest_signed(); sha = M["sha"]
            out.update(latest=sha[:7], full=sha, latest_date=M.get("date", ""), message=M.get("note", ""), signed=True)
        if cur and cur != sha:
            try:
                C = json.loads(_get(f"https://api.github.com/repos/{REPO}/compare/{cur}...{sha}"))
                out["available"] = C.get("status") == "ahead"          # "behind"/"diverged" means local work: leave it alone
                out["commits"] = [{"sha": c["sha"][:7], "message": c["commit"]["message"].split("\n")[0],
                                   "date": c["commit"]["committer"]["date"]} for c in reversed(C.get("commits", []))][:30]
                out["count"] = C.get("ahead_by", len(out["commits"]))
            except Exception:
                out["available"] = True                               # our commit is unknown to GitHub: offer the latest
                out["commits"] = [{"sha": sha[:7], "message": out["message"], "date": out["latest_date"]}]
                out["count"] = 1
        elif not cur:
            out["available"] = True; out["unknown_version"] = True
            out["commits"] = [{"sha": sha[:7], "message": out["message"], "date": out["latest_date"]}]; out["count"] = 1
    except RuntimeError as e:
        out["error"] = str(e)
    except Exception as e:
        out["error"] = "Could not reach GitHub" + (" (rate limit, try later)" if "403" in str(e) else "")
    if not out["error"]:
        with _lock: _cache.update(t=time.time(), v=out)
    return out

def status():
    return dict(_state)

def _set(**k): _state.update(k)

def _hash(*names):
    h = hashlib.sha256()
    for n in names:
        p = ROOT / n
        if p.exists(): h.update(p.read_bytes())
    return h.hexdigest()

REQ = tuple("dependencies/" + name for name in
            ("requirements.txt", "requirements-ocr.txt", "requirements-lips.txt",
             "requirements-gpu.txt", "constraints.txt"))

def _pip():
    py = sys.executable
    con = ["-c", "dependencies/constraints.txt"] if (ROOT / "dependencies/constraints.txt").exists() else []
    def run(*a): return subprocess.run([py, "-m", "pip", "install", "--quiet", "--disable-pip-version-check", *con, *a],
                                       cwd=str(ROOT), capture_output=True, text=True, **__import__('clipsurge.osx', fromlist=['bg']).bg())
    r = run("-r", "dependencies/requirements.txt")
    if r.returncode: raise RuntimeError("Installing packages failed: " + (r.stderr or r.stdout)[-300:])
    if (ROOT / "dependencies/requirements-ocr.txt").exists(): run("-r", "dependencies/requirements-ocr.txt", "--no-deps")
    if (ROOT / "dependencies/requirements-lips.txt").exists(): run("-r", "dependencies/requirements-lips.txt", "--no-deps")
    try:
        if subprocess.run(["nvidia-smi"], capture_output=True, **__import__('clipsurge.osx', fromlist=['bg']).bg()).returncode == 0 and (ROOT / "dependencies/requirements-gpu.txt").exists():
            run("-r", "dependencies/requirements-gpu.txt")
    except Exception: pass

def _apply(sha):
    try:
        before = _hash(*REQ)
        if mode() == "git":
            _set(stage="Downloading changes", pct=20)
            if _git("status", "--porcelain", "--untracked-files=no").stdout.strip():
                raise RuntimeError("This copy has local changes. Commit or stash them first, then update.")
            r = _git("pull", "--ff-only", "origin", BRANCH)
            if r.returncode: raise RuntimeError("git pull failed: " + (r.stderr or r.stdout)[-300:])
        else:
            _set(stage="Downloading the update", pct=10)
            tmp = Path(tempfile.mkdtemp(prefix="clipsurge-upd-"))
            try:
                _set(stage="Checking the update's signature", pct=8)
                M = latest_signed()
                if M["sha"] != sha: raise RuntimeError("The signed update changed while updating. Try again.")
                z = tmp / "u.zip"; z.write_bytes(_get(f"https://github.com/{REPO}/archive/{sha}.zip", 180))
                _set(stage="Unpacking", pct=35)
                with zipfile.ZipFile(z) as f:
                    for n in f.namelist():                          # never write outside the folder
                        if n.startswith("/") or ".." in Path(n).parts: raise RuntimeError("The update contains an unsafe path.")
                    f.extractall(tmp / "x")
                src = next((tmp / "x").iterdir())
                _set(stage="Checking every file against the signed list", pct=45)
                check_tree(src, M)
                for p in src.rglob("*.py"):                         # a broken file must never replace a working install
                    py_compile.compile(str(p), cfile=str(tmp / "chk.pyc"), doraise=True)
                _set(stage="Installing the new files", pct=55)
                for p in src.rglob("*"):
                    rel = p.relative_to(src)
                    if rel.parts[0] in KEEP or p.is_dir(): continue
                    dst = ROOT / rel; dst.parent.mkdir(parents=True, exist_ok=True)
                    for k in range(20):
                        try: shutil.copy2(p, dst); break
                        except PermissionError:
                            if k == 19: raise
                            time.sleep(0.1)
            finally:
                shutil.rmtree(tmp, ignore_errors=True)
        if _hash(*REQ) != before:
            _set(stage="Updating packages (can take a few minutes)", pct=70); _pip()
        VFILE.write_text(json.dumps({"sha": sha, "date": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}), "utf-8")
        _cache.update(t=0, v=None)
        _set(stage="restarting", pct=95)
        time.sleep(0.6)
        subprocess.Popen([sys.executable, "-m", "clipsurge.relaunch"], cwd=str(ROOT), close_fds=True, stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **__import__('clipsurge.osx', fromlist=['bg']).bg(True))
        time.sleep(0.7); os._exit(0)
    except Exception as e:
        _set(stage="error", error=str(e)[:400], pct=0)

def apply(busy):
    """Starts the update in the background. Refuses while videos are processing (the restart would interrupt them)."""
    if busy: raise RuntimeError(f"{busy} video{'s are' if busy > 1 else ' is'} still processing. Wait for them to finish, then update.")
    if _state["stage"] not in ("idle", "error"): return status()
    v = check(True)
    if v["error"]: raise RuntimeError(v["error"])
    if not v["available"]: raise RuntimeError("Already up to date.")
    _set(stage="Starting", pct=3, error="")
    threading.Thread(target=_apply, args=(v["full"],), daemon=True).start()
    return status()
