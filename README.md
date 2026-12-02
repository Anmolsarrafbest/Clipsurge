<p align="center">
  <img src="docs/banner.png" alt="Clipsurge" width="100%">
</p>

<p align="center">
  <b>Clipsurge finds the best moments in your long videos and turns them into captioned clips for Shorts, TikTok and Reels.<br>It runs on your own computer.</b>
</p>

<p align="center">
  <a href="https://github.com/unlimitedera/Clipsurge/actions/workflows/checks.yml"><img src="https://github.com/unlimitedera/Clipsurge/actions/workflows/checks.yml/badge.svg" alt="Checks"></a>
  <img src="https://img.shields.io/badge/Windows%20%7C%20macOS%20%7C%20Linux-c9ff3d?style=flat-square&labelColor=111417" alt="Windows, macOS and Linux">
  <img src="https://img.shields.io/badge/Python-3.11-c9ff3d?style=flat-square&labelColor=111417" alt="Python 3.11">
  <img src="https://img.shields.io/badge/price-free-c9ff3d?style=flat-square&labelColor=111417" alt="Free">
  <img src="https://img.shields.io/badge/watermark-none-c9ff3d?style=flat-square&labelColor=111417" alt="No watermark">
</p>

<p align="center">
  <a href="#install"><b>Install</b></a> &nbsp;·&nbsp;
  <a href="#what-it-does"><b>Features</b></a> &nbsp;·&nbsp;
  <a href="#screenshots"><b>Screenshots</b></a> &nbsp;·&nbsp;
  <a href="docs/USAGE.md"><b>Guide</b></a> &nbsp;·&nbsp;
  <a href="docs/INSTALL.md"><b>Install guide</b></a> &nbsp;·&nbsp;
  <a href="CONTRIBUTING.md"><b>Contributing</b></a>
</p>

<p align="center">
  <img src="docs/screenshots/hero.png" alt="Clipsurge with three finished clips" width="100%">
</p>

## How it works

Paste a link or pick a file. Clipsurge does the rest and shows live progress for every step.

```mermaid
flowchart LR
    A["Link or file"] --> B["Download"]
    B --> C["Speech to text"]
    C --> D["Find moments"]
    D --> E["Crop and captions"]
    E --> F["Export or upload"]
```

The demo above is a 12 minute film. Clipsurge made 8 clips from it in about 12 minutes on a PC with an RTX 3090, and 5 of those minutes were the download.

## Install

**Windows 10 or 11.** Open PowerShell and run:

```powershell
irm unlimitedera.github.io/clipsurge | iex
```

**macOS or Linux.** Open Terminal and run:

```bash
curl -fsSL https://raw.githubusercontent.com/unlimitedera/Clipsurge/main/install.sh | bash
```

The installer gets Python 3.11 and ffmpeg if they are missing, puts everything in one folder, and opens Clipsurge in your browser at `http://127.0.0.1:8420`. Only your own computer can open that page. Running the same command again repairs an install and keeps your projects, videos and keys.

<details>
<summary><b>Download size and what gets installed</b></summary>
<br>

Measured on Windows, November 2026. Most of it is downloaded once.

| Part | Download | On disk | When |
|---|---|---|---|
| Clipsurge itself | 2 MB | 5 MB | always |
| Python packages (video, speech, vision) | 200 MB | 720 MB | always |
| Python 3.11 | 26 MB | 100 MB | only if you do not have it |
| ffmpeg | 206 MB | 600 MB | only if you do not have it |
| NVIDIA GPU libraries | 1.3 GB | 2.0 GB | only with an NVIDIA graphics card, for faster speech to text |
| Speech model, downloaded on first use | 0.5 GB | 0.5 GB | *small*, the default |
| Bigger speech model | 3.1 GB | 3.1 GB | *large-v3*, used for Arabic and other non-Latin languages |

That is about 0.9 GB without an NVIDIA card and about 2.2 GB with one. The disk sizes for Python and ffmpeg are estimates; the rest were measured. A local AI model is optional and separate (a small one is about 0.4 GB).

- On a Mac, speech to text runs on the processor, so it is slower than on a PC with an NVIDIA card.
- On Linux with an NVIDIA card, the installer adds the GPU libraries like on Windows.
- Every change is tested automatically on Windows, macOS and Ubuntu, including a full run of the installer. It has not been tried by hand on a real Mac yet.

Options, uninstalling and troubleshooting are in [docs/INSTALL.md](docs/INSTALL.md).
</details>

## What it does

<table>
<tr>
<td width="50%" valign="top">

### Finds the moments
- Reads what is said, how loud it gets, on-screen text in games, and chat spikes on YouTube, Twitch and Kick replays.
- Follows your goals per project, like "clutch plays" or "funny reactions", and skips what you tell it to skip.
- Can scan only part of a long video, for example 1:00:00 to 1:30:00.
- Starts each clip at the beginning of a sentence and keeps the whole point in it.
- Learns from the clips you keep, delete and post.

</td>
<td width="50%" valign="top">

### Makes the clips
- Any shape: vertical 9:16, portrait 4:5, square 1:1 or wide 16:9.
- Smart crop: webcam on top with the game below, follow a face, cut to whoever is talking, or place the crop yourself.
- Word by word captions in several styles, in any language, including Arabic and other right to left scripts.
- Optional extras: jump cuts, key words that stand out, emoji, a hook headline, translated captions, B-roll and a cover picture.
- A voice can read the title at the start, and a bad language filter can bleep captions and narration.

</td>
</tr>
<tr>
<td width="50%" valign="top">

### Helps you finish
- A full clip editor for timing, crop, captions, sound, look, shape and cover.
- Edit, render or download many clips at once, as one zip.
- Upload to YouTube Shorts and TikTok, or schedule uploads within each platform's daily limits.
- YouTube chapters and a best-of video for the full-length upload.
- Interface in English or Spanish, dark or light.

</td>
<td width="50%" valign="top">

### SurgeAI, the assistant
- A chat helper on every screen that knows your goals, clips, scores, transcripts and upload results.
- Ask for the talking points of a video and click one to watch that part.
- Edit by chat: "make clip 3 square", "cut the pauses out of clip 2", "add a hook to clip 5".
- Title ideas, tags and what to clip next.
- Agents such as Hermes and Claude Code can control the whole app over MCP.

</td>
</tr>
</table>

## Screenshots

<table>
<tr>
<td width="50%"><img src="docs/screenshots/clips.png" alt="Clips grid"><br><b>Clips.</b> Every moment gets a score, a title, tags and burned-in captions.</td>
<td width="50%"><img src="docs/screenshots/chat.png" alt="SurgeAI chat"><br><b>SurgeAI.</b> The talking points of a video. Click one to watch it.</td>
</tr>
<tr>
<td width="50%"><img src="docs/screenshots/editor-shape.png" alt="Shape and extras"><br><b>Shape and extras.</b> Change the shape, cut pauses, add a hook or B-roll.</td>
<td width="50%"><img src="docs/screenshots/editor-cover.png" alt="Cover picture"><br><b>Covers.</b> The sharpest frame with the biggest face, plus a title.</td>
</tr>
<tr>
<td width="50%"><img src="docs/screenshots/video.png" alt="Video page"><br><b>A video.</b> Every step with live progress, and goals for this video.</td>
<td width="50%"><img src="docs/screenshots/titles.png" alt="Title lab"><br><b>Title lab.</b> Title options checked against what the clip says.</td>
</tr>
<tr>
<td width="50%"><img src="docs/screenshots/editor-crop.png" alt="Crop options"><br><b>Crop.</b> Eight ways to fit the picture, from automatic to manual.</td>
<td width="50%"><img src="docs/screenshots/clips-light.png" alt="Light theme"><br><b>Light theme.</b> Every screen works in light and dark.</td>
</tr>
</table>

Demo footage is *Tears of Steel* by the Blender Foundation, [CC BY 3.0](https://creativecommons.org/licenses/by/3.0/). No personal data is shown.

## Quick start

1. **Create a project.** Pick a video type (Auto, Gaming, Podcast, Tutorial) and add what to look for.
2. **Add videos.** Paste links from YouTube, Twitch and other sites, or pick files from your computer.
3. **Wait for the pipeline.** Each step shows its progress. You can leave the page and come back.
4. **Review the clips.** Play them, edit any of them, and delete the ones you do not want.
5. **Download or upload.** Save the MP4, or send it to YouTube or TikTok.

The step by step guide is in [docs/USAGE.md](docs/USAGE.md).

## Requirements

- Windows 10 or 11 (64 bit), macOS 13 or newer, or a 64 bit Linux such as Ubuntu 22.04 or newer
- 8 GB of RAM or more
- 2 GB of free disk space (5 GB with an NVIDIA card and the big speech model), plus room for your videos
- An NVIDIA graphics card makes speech to text several times faster, but it is not required
- An internet connection to install, to download videos from links, and for narration voices

## AI model (optional)

Clipsurge works without one. With an AI model it rates moments, writes titles and hooks, translates captions and powers SurgeAI. Open **Settings > AI and agents** and connect LM Studio, Ollama, llama.cpp (Clipsurge can download and run it for you) or any OpenAI compatible provider. The first-run setup suggests a model size that fits your graphics card, from 3B to 8B.

## Privacy

Videos, transcripts, clips and settings stay on your computer, and nothing is uploaded unless you press upload. The optional community model shares only anonymous numbers, after you turn it on and preview exactly what would be sent. [Where your data and secrets live](docs/USAGE.md#23-where-your-data-and-secrets-live) lists every file that holds keys or sign-ins.

## Updates

Clipsurge tells you when an update is ready and installs it with one click. Every update is signed, and the app checks the signature and every file before it installs anything.

## Contributing

Bug reports and ideas are welcome as [issues](https://github.com/unlimitedera/Clipsurge/issues). To send code, read [CONTRIBUTING.md](CONTRIBUTING.md) first.

## Credits

Clipsurge is built on open source projects including yt-dlp, FFmpeg, faster-whisper, OpenCV, YuNet, RapidOCR, FastAPI and llama.cpp. The full list with licenses is in [CREDITS.md](CREDITS.md) and in the app under **Settings > About**.

## License

Copyright (c) 2026 unlimitedera. All Rights Reserved.

Clipsurge is free to download and use, for personal or commercial work, and the clips you make are yours. Copying, reselling, hosting or modifying the app needs written permission. See [LICENSE](LICENSE) and [TERMS.md](TERMS.md). Created by **unlimitedera**.
