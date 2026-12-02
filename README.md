<p align="center">
  <img src="docs/banner.png" alt="Clipsurge" width="100%">
</p>

<p align="center">
  Clipsurge finds the best moments in long videos, crops them to 9:16, adds captions and exports them, all on your own computer.
</p>

<p align="center">
  <a href="#install-one-powershell-command"><b>Install</b></a> &nbsp;·&nbsp;
  <a href="docs/USAGE.md"><b>How to use</b></a> &nbsp;·&nbsp;
  <a href="docs/INSTALL.md"><b>Install guide</b></a> &nbsp;·&nbsp;
  <a href="CREDITS.md"><b>Credits</b></a>
</p>

<p align="center">
  <img src="docs/screenshots/01-projects.png" alt="Clipsurge projects page" width="90%">
</p>

> **Copyright (c) 2026 unlimitedera. All Rights Reserved.** Clipsurge is free to download and use, for personal or commercial work, and the clips you make are yours. Copying, reselling, hosting or modifying the app needs written permission from the author. See [LICENSE](LICENSE) and [TERMS.md](TERMS.md).

## Install (one PowerShell command)

Open **PowerShell** and run:

```powershell
irm unlimitedera.github.io/clipsurge | iex
```

It installs Python 3.11 and ffmpeg if you do not have them, sets everything up in `%LOCALAPPDATA%\Clipsurge`, adds a Desktop shortcut, and opens Clipsurge in your browser at `http://127.0.0.1:8420`. Run the same command again any time to update. Your projects, videos and keys are kept.

**Download size:** about **0.9 GB** on a PC without an NVIDIA card, about **2.2 GB** with one (it adds the GPU libraries). That includes the speech model, which downloads the first time you use it. Details below and in [docs/INSTALL.md](docs/INSTALL.md#download-size).

### Download size

Measured on Windows, November 2026. Most of it is one time.

| Part | Download | On disk | When |
|---|---|---|---|
| Clipsurge itself | 2 MB | 5 MB | always |
| Python packages (video, speech, vision) | 200 MB | 720 MB | always |
| Python 3.11 | 26 MB | 100 MB | only if you do not have it |
| ffmpeg (portable copy) | 206 MB | 600 MB | only if you do not have it |
| NVIDIA GPU libraries | 1.3 GB | 2.0 GB | only if an NVIDIA graphics card is found (makes speech to text much faster) |
| Speech model, downloaded the first time you use it | 0.5 GB | 0.5 GB | *small*, the default |
| Bigger speech model | 3.1 GB | 3.1 GB | *large-v3*, used automatically for Arabic and other non-Latin languages |

**Typical totals:** about **0.9 GB** to download on a PC without an NVIDIA card, about **2.2 GB** with one. Allow **2 GB** free (no NVIDIA card) or **5 GB** (NVIDIA card plus the big speech model), plus room for your videos and clips.

The disk sizes for Python 3.11 and ffmpeg are estimates; the other figures were measured. Local AI models are optional and separate (a small one is about 0.4 GB).

## Install on macOS or Linux

Open **Terminal** and run:

```bash
curl -fsSL https://raw.githubusercontent.com/unlimitedera/Clipsurge/main/install.sh | bash
```

It uses your Python 3.11 or 3.12 (or gets a private Python 3.11), installs ffmpeg with Homebrew or your package manager if it is missing (this may ask for your password), sets everything up in `~/Applications/Clipsurge` on a Mac or `~/.local/share/clipsurge` on Linux, and opens Clipsurge in your browser. Start it later with `start.sh` in that folder (on Linux it is also in your app menu).

Good to know:
- On a Mac, speech to text runs on the processor, so it is slower than on a PC with an NVIDIA card. Apple's graphics chip is not used for it.
- On Linux with an NVIDIA card, the installer adds the GPU speech libraries like on Windows.
- Every change to Clipsurge is checked automatically on macOS, Ubuntu and Windows: the installer runs from start to finish, the tests pass, and test clips are rendered in every shape. It has not yet been tried by hand on a real Mac.

Full guide, options and troubleshooting: [docs/INSTALL.md](docs/INSTALL.md)

## What it does

| | |
|---|---|
| **Find the best moments** | Reads the speech, loudness, on-screen text and YouTube chat spikes. An optional local AI model rates the moments and writes titles. |
| **Projects with goals** | Tell it what to look for ("clutch plays", "funny reactions") and what to skip. Every video in the project follows those goals. |
| **Smart vertical crop** | Webcam on top with gameplay below, centre slice, whole screen with blur, follow a face, **cut to whoever is speaking**, or place the crop yourself. |
| **Captions** | Word by word captions in several styles (pop, bold, neon, on a box and more), in any language, including Arabic and other right to left languages. Key words can stand out in yellow and matching emoji can pop up. |
| **Translated captions** | Show the captions in another language, for example English captions on an Arabic video. Uses your AI model. |
| **Any shape** | Vertical 9:16, portrait 4:5, square 1:1 or wide 16:9, per clip or as the default. |
| **Jump cuts** | Cut long pauses and filler words (um, uh) out of a clip so it moves faster. |
| **Hook text** | A big headline over the first seconds, written by the AI from the clip or by you. |
| **B-roll** | The AI picks things that are said and shows a short matching video over them, from your own folder or free Pexels videos. |
| **Cover pictures** | A thumbnail per clip: the best frame, cropped to the clip's shape, with a big title. |
| **Long video tools** | YouTube chapters for the full video, and a best-of video made from the clips you keep. |
| **Batch actions** | Keep, render, restyle or download many clips at once, as one zip. |
| **Title narration** | A voice reads the clip title at the start, with the title shown on screen if you like. |
| **Manual clipping** | Watch the full video and mark your own clips on a loudness timeline. |
| **Editor** | Timing, crop, captions, sound (noise reduction, voice effects, music with ducking), look (speed, fades, colour). |
| **Upload** | Send clips to YouTube Shorts and TikTok with a live progress box. Each platform's rules, limits and a warning before bursts of posts are built in: [docs/PLATFORMS.md](docs/PLATFORMS.md). |
| **SurgeAI** | Tell him "clip number 3" after he finds moments you missed and he makes the clip. |
| **SurgeAI chat** | Meet SurgeAI, the animated bot you can open on any screen. Chat with your own model: ideas for clips, titles, tags, and how to raise scores. It sees your goals, clips, scores, transcript and upload results. |
| **Agents** | Control everything from Hermes, Claude Code or any MCP client. |
| **Bad language filter** | Captions show F*** and the title narrator only says the first part of a curse word. Set it globally, per project, per video or per clip. |
| **Learns from your uploads** | Reads the views, likes and comments of what you post, shows what works for you, and adds fitting trending tags to uploads. |
| **Updates** | Tells you when a new version is on GitHub and updates itself with one click. |
| **Private** | Videos, transcripts and clips stay on your computer. |

## Screenshots

| | |
|---|---|
| ![Video page](docs/screenshots/03-video-page.png) | ![Clips](docs/screenshots/05-clips.png) |
| **A video**: pipeline steps with a redo button on each, per video goals, webcam picker | **Clips**: scored moments with captions already burned in |
| ![Manual clipper](docs/screenshots/06-manual-clipper.png) | ![Editor](docs/screenshots/07-editor-crop.png) |
| **Manual clipper**: mark parts on the loudness timeline, choose crop and captions | **Clip editor**: crop styles including cut to speaker |
| ![Overview](docs/screenshots/02-overview.png) | ![Webcam picker](docs/screenshots/16-webcam-picker.png) |
| **Overview**: status, minutes reviewed, ranking | **Webcam picker**: drag a box when the webcam is not found |
| ![Upload box](docs/screenshots/17-upload-tray.png) | ![Transfers](docs/screenshots/15-transfers.png) |
| **Upload box**: live progress and the link when done | **Transfers**: uploads and downloads history |
| ![Settings](docs/screenshots/09-settings-ai.png) | ![Narration](docs/screenshots/10-settings-narration.png) |
| **Settings**: categories with search | **Narration** settings |

The screenshots use demo videos made from synthetic speech. No personal data is shown.

## Quick start

1. **Create a project.** Projects > New project. Pick a video type (Auto, Gaming, Podcast, Tutorial) and add what to look for.
2. **Add videos.** Press **Add video** on the project card. Paste links (YouTube, Twitch and more), pick files from your PC, or upload.
3. **Wait for the pipeline.** Get video, transcribe, find moments, crop and captions, export. Each step shows live progress.
4. **Review the clips.** Open a video, play the clips, edit any of them, delete the ones you do not want.
5. **Upload or download.** Use the MP4 link, or **Upload to YouTube**.

The step by step tutorials are in [docs/USAGE.md](docs/USAGE.md).

## Requirements

- Windows 10 or 11 (64 bit), macOS 13 or newer, or a 64 bit Linux such as Ubuntu 22.04 or newer
- 2 GB of free disk space for the install (5 GB with an NVIDIA card and the big speech model), plus space for your videos
- 8 GB RAM or more. A graphics card from NVIDIA makes speech to text several times faster, but it is not required.
- An internet connection to install, to download videos from links, and for narration voices

## Connect an AI model (optional)

Everything works without one. To get smarter ratings, titles and moment search, open **Settings > AI and agents** and connect any OpenAI compatible model: LM Studio, Ollama, llama.cpp (Clipsurge can run one for you), or a cloud provider.

## Control it from an agent

Settings > AI and agents > Agent control (MCP) shows the exact command for Hermes, Claude Code and Claude Desktop. Agents can create projects, add videos, check progress, search moments, add clips and upload.

## Credits

Clipsurge is built on many open source projects: yt-dlp, FFmpeg, faster-whisper, OpenCV, YuNet, RapidOCR, FastAPI, llama.cpp and more. Full list with licenses: [CREDITS.md](CREDITS.md). It is also in the app under **Settings > About > Credits**.

## Author

Created by **unlimitedera**.

## License

Copyright (c) 2026 unlimitedera. All Rights Reserved. See [LICENSE](LICENSE). Free to use; the clips you make are yours. To ask about anything the license does not allow, open an issue on this repository or contact the author through GitHub.
