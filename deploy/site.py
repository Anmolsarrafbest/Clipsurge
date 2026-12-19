# Copyright (c) 2026 unlimitedera. All Rights Reserved.
"""Build the public website pages (homepage, privacy policy, terms) for https://unlimitedera.github.io/

    python deploy/site.py OUT_DIR [--verify google-site-verification-token]

docs/PRIVACY.md and docs/TERMS.md are the source; the pages are made from them so the website never drifts from the repository.
The token from Google Search Console (HTML tag method) goes into the homepage's <head>."""
import html, re, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REPO = "https://github.com/unlimitedera/Clipsurge"
EMAIL = "unlimitederaa@proton.me"

CSS = """body{font:16px/1.6 system-ui,-apple-system,Segoe UI,Roboto,sans-serif;margin:0;background:#0d0f12;color:#e8eaed}
main{max-width:860px;margin:0 auto;padding:32px 22px 60px}a{color:#c6ff3d}h1,h2,h3{line-height:1.25}h1{font-size:2.1em;margin:.2em 0}
h2{margin-top:1.8em;border-bottom:1px solid #2a2f36;padding-bottom:.25em}table{border-collapse:collapse;width:100%;margin:1em 0;font-size:.95em}
th,td{border:1px solid #2a2f36;padding:8px 10px;text-align:left;vertical-align:top}th{background:#161a1f}code{background:#161a1f;padding:2px 5px;border-radius:4px}
pre{background:#161a1f;padding:12px 14px;border-radius:8px;overflow:auto}nav{display:flex;gap:18px;flex-wrap:wrap;padding:14px 22px;border-bottom:1px solid #2a2f36;max-width:860px;margin:0 auto}
nav b{margin-right:auto;color:#c6ff3d}footer{color:#9aa0a6;font-size:.9em;margin-top:3em;border-top:1px solid #2a2f36;padding-top:1em}img{max-width:100%;border-radius:10px}
.lead{font-size:1.15em;color:#c9cdd2}"""

def inline(t):
    t = html.escape(t, quote=False)
    t = re.sub(r"`([^`]+)`", r"<code>\1</code>", t)
    t = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", t)
    def link(m):
        txt, url = m.group(1), m.group(2)
        if url.startswith("mailto:") or url.startswith("http") or url.startswith("#"): pass
        elif url in ("PRIVACY.md", "TERMS.md", "docs/PRIVACY.md", "docs/TERMS.md"):
            url = Path(url).stem.lower() + ".html"
        else: url = f"{REPO}/blob/main/{'docs/' if not url.startswith('../') else ''}{url.removeprefix('../')}"
        return f'<a href="{html.escape(url)}">{txt}</a>'
    return re.sub(r"\[([^\]]+)\]\(([^)]+)\)", link, t)

def md(text):
    """The small part of Markdown these documents use: headings, paragraphs, lists, tables, bold, code, links."""
    out, lines, i = [], text.splitlines(), 0
    while i < len(lines):
        ln = lines[i]
        if not ln.strip(): i += 1; continue
        m = re.match(r"^(#{1,4})\s+(.*)", ln)
        if m: n = len(m.group(1)); out.append(f"<h{n}>{inline(m.group(2))}</h{n}>"); i += 1; continue
        if ln.lstrip().startswith("|"):
            rows = []
            while i < len(lines) and lines[i].lstrip().startswith("|"):
                cells = [c.strip() for c in lines[i].strip().strip("|").split("|")]
                if not all(re.fullmatch(r":?-{3,}:?", c) for c in cells): rows.append(cells)
                i += 1
            out.append("<table><tr>" + "".join(f"<th>{inline(c)}</th>" for c in rows[0]) + "</tr>"
                       + "".join("<tr>" + "".join(f"<td>{inline(c)}</td>" for c in r) + "</tr>" for r in rows[1:]) + "</table>")
            continue
        if re.match(r"^\s*([-*]|\d+\.)\s+", ln):
            tag = "ol" if re.match(r"^\s*\d+\.", ln) else "ul"; items = []
            while i < len(lines) and (re.match(r"^\s*([-*]|\d+\.)\s+", lines[i]) or (lines[i].startswith("  ") and lines[i].strip() and items)):
                if re.match(r"^\s*([-*]|\d+\.)\s+", lines[i]): items.append(re.sub(r"^\s*([-*]|\d+\.)\s+", "", lines[i]))
                else: items[-1] += " " + lines[i].strip()
                i += 1
            out.append(f"<{tag}>" + "".join(f"<li>{inline(x)}</li>" for x in items) + f"</{tag}>"); continue
        para = []
        while i < len(lines) and lines[i].strip() and not re.match(r"^(#{1,4}\s|\s*\||\s*([-*]|\d+\.)\s)", lines[i]):
            para.append(lines[i].strip()); i += 1
        out.append("<p>" + inline(" ".join(para)) + "</p>")
    return "\n".join(out)

def page(title, body, head=""):
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(title)}</title><meta name="description" content="Clipsurge turns long videos into captioned short clips on your own computer.">{head}
<style>{CSS}</style></head><body><nav><b>Clipsurge</b><a href="./">Home</a><a href="privacy.html">Privacy Policy</a><a href="terms.html">Terms of Service</a><a href="{REPO}">GitHub</a></nav>
<main>{body}<footer>Clipsurge is made by unlimitedera. Contact: <a href="mailto:{EMAIL}">{EMAIL}</a> ·
<a href="privacy.html">Privacy Policy</a> · <a href="terms.html">Terms of Service</a></footer></main></body></html>
"""

HOME = f"""<h1>Clipsurge</h1>
<p class="lead">Clipsurge is a desktop app that turns long videos (streams, podcasts, talks) into captioned vertical clips for
YouTube Shorts, TikTok and Reels. It runs on your own computer with local AI models, for Windows, macOS and Linux.</p>
<img src="https://raw.githubusercontent.com/unlimitedera/Clipsurge/main/docs/screenshots/clips.png" alt="Clipsurge showing the clips it found in a video">
<h2>What it does</h2>
<ul><li>Transcribes the video and finds the strongest moments from the speech, the loudness, the chat replay and viewer comments.</li>
<li>Cuts each moment to a complete thought, follows whoever is speaking, and adds captions in the spoken language.</li>
<li>Lets you review, edit, retitle and redo clips, and learns from your choices.</li>
<li>Uploads the clips you choose to your YouTube channel or posts them to TikTok, when you connect an account and press upload or schedule a post.</li></ul>
<h2>How Clipsurge uses your Google account</h2>
<p>Connecting YouTube is optional. If you connect it, Clipsurge uses the YouTube Data API only to upload the clips you choose
(<code>youtube.upload</code>) and to read your channel's name and totals and the view, like and comment counts of those uploads
(<code>youtube.readonly</code>), so it can show your results. This data stays on your computer, is never sent to unlimitedera or
anyone else, and is not used for ads or to train AI models. Clipsurge's use and transfer of information received from Google APIs
to any other app will adhere to the <a href="https://developers.google.com/terms/api-services-user-data-policy">Google API Services
User Data Policy</a>, including the Limited Use requirements. Details are in the <a href="privacy.html">Privacy Policy</a>.</p>
<h2>Install</h2>
<p>Windows (PowerShell):</p><pre>irm unlimitedera.github.io/clipsurge | iex</pre>
<p>macOS and Linux:</p><pre>curl -fsSL https://raw.githubusercontent.com/unlimitedera/Clipsurge/main/install.sh | bash</pre>
<p>Source code, guides and releases: <a href="{REPO}">{REPO}</a></p>
<h2>Contact</h2><p>Questions, support or privacy requests: <a href="mailto:{EMAIL}">{EMAIL}</a></p>"""

def build(out, token=None):
    out = Path(out); out.mkdir(parents=True, exist_ok=True)
    head = f'<meta name="google-site-verification" content="{html.escape(token)}">' if token else ""
    (out / "index.html").write_text(page("Clipsurge: long videos into short clips, on your computer", HOME, head), "utf-8")
    (out / "privacy.html").write_text(page("Privacy Policy - Clipsurge", md((ROOT / "docs/PRIVACY.md").read_text("utf-8"))), "utf-8")
    terms = (ROOT / "docs/TERMS.md").read_text("utf-8").replace("# Terms of use", "# Terms of Service", 1)
    (out / "terms.html").write_text(page("Terms of Service - Clipsurge", md(terms)), "utf-8")
    return [out / n for n in ("index.html", "privacy.html", "terms.html")]

if __name__ == "__main__":
    tok = sys.argv[sys.argv.index("--verify") + 1] if "--verify" in sys.argv else None
    for p in build(sys.argv[1], tok): print("wrote", p)
