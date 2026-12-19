# Clipsurge Project Context

## 1. Project Overview & Goal

Clipsurge is a local-first video editing and publishing app that finds candidate highlights in recordings, streams, and online videos and turns them into captioned clips. Its browser UI groups videos into projects with shared editorial goals and lets users review, reframe, edit, search, and publish the results. A separate Windows-oriented gameplay pipeline creates game-specific Shorts and can publish full recordings, Shorts, and edited long-form videos to YouTube. An optional community service aggregates opted-in numeric feedback and serves signed ranking weights to clients.

- **Interactive workflow.** Create a project, enter ideas to look for or avoid, add source URLs or local videos, follow processing, review candidate clips, then export media or publish. Manual clipping, video outlines and chapters, best-of compilation, and bulk edits are available after ingest.
- **Assistant workflow.** SurgeAI reads project or video context, finds moments, previews footage, answers questions, and applies supported edits. The separate MCP process exposes a smaller tool set against the same local service.
- **Automation.** The channel watcher creates local jobs from new eligible YouTube uploads. The app's publishing scheduler processes due YouTube clips. The independent nightly gameplay script scans a recording library, renders with presets, and maintains its own upload ledger and retry state.
- **Learning.** Local keep/discard choices, edits, and results inform ranking. With sharing enabled, the client can send numeric training records and pull a signed community model.

## 2. Tech Stack & Dependencies

| Purpose | Stack and key dependencies |
| --- | --- |
| Core and HTTP | Python 3.11, `fastapi==0.165.0`, `uvicorn[standard]==0.54.0`, `pydantic==2.14.4`, `python-multipart==0.0.34`, `httpx==0.28.1`, and the Python standard library. The MCP bridge uses `mcp==1.30.0`. |
| UI | Static HTML, CSS, and vanilla JavaScript using DOM APIs, Fetch, browser Storage, and hash routing. Assets are served directly by FastAPI.  |
| Ingest and export | `yt-dlp>=2026.11.23`, external FFmpeg/FFprobe, `ffmpeg-normalize==1.45.3`, `OpenTimelineIO==0.18.1`, `Pillow==13.0.0`, and `obsws-python==1.8.1`. Caption burning requires an FFmpeg build with libass. |
| Speech, vision, and signals | `faster-whisper==1.2.1` (CTranslate2), `opencv-python-headless==4.11.0.86`, `numpy==2.4.6`, `onnxruntime==1.32.0`, `pyclipper==1.4.0`, `shapely==2.2.0`, `matplotlib==3.11.2`, and `absl-py==2.5.1`. Optional OCR uses `rapidocr-onnxruntime==1.4.4` and optional lip landmarks use `mediapipe==1.2.3`. Windows/Linux GPU requirements list `nvidia-cublas-cu12` and `nvidia-cudnn-cu12`. |
| Narration and localization | `edge-tts==7.3.1` for network narration, `arabic-reshaper==3.1.1` and `python-bidi==0.6.12` for RTL captions, plus browser translation dictionaries. |
| Storage and trust | Files and JSON/JSONL for the desktop app and gameplay suite, SQLite via `sqlite3` for community contributions, `cryptography==50.0.2` for Ed25519, and `truststore==0.10.5` for system TLS trust. |
| Publishing clients | `google-api-python-client==2.202.0` and `google-auth-oauthlib==1.5.0` for YouTube Data API and desktop OAuth. Gameplay also directly uses transitive `httplib2`, `google-auth`, and `google-auth-httplib2`. TikTok uses direct HTTP calls. |
| Installation, deployment, and checks | Pip, `venv`, `constraints.txt`, PowerShell and batch on Windows, Bash on macOS/Linux, `pytest` for tests, Node.js for JS syntax checks when available, GitHub Actions, Docker Compose, and Caddy. The base manifest also declares `PyYAML` and `six`. |

Optional network integrations include YouTube, Twitch and Kick media or chat, Google OAuth and YouTube insights, TikTok Content Posting, OBS WebSocket, GitHub releases and model downloads, Hugging Face model search and downloads, Pexels B-roll, Brave Search and public search/trend sources, and an operator-configured community server. Optional LLM providers include LM Studio, Ollama, llama.cpp, OpenAI, OpenRouter, Anthropic, and custom/agent endpoints. Inspect `clipsurge/llm.py` for the implemented request contract.

## 3. Filtered Directory Tree

The tree lists the tracked project files and non-ignored additions from the current working copy, filtered to source, documentation, configuration templates, and fixtures. SVG is text. The shipped face model, HUD template, screenshots, and icon binaries are discussed where they affect runtime.

```text
Clipsurge-Test/
├── .gitattributes
├── .github/
│   └── workflows/
│       └── checks.yml
├── .gitignore
├── AutoHighlights/
│   ├── auto_highlights.py
│   └── Make-Highlights.bat
├── benchmarks/
│   ├── arabic_real_video.py
│   ├── arabic_wer.py
│   ├── asd_scores.py
│   ├── av_sync.py
│   ├── bench.py
│   ├── boundaries_pair.py
│   ├── boundaries.py
│   ├── cases.json
│   ├── chat_seek.py
│   ├── chat_vs_clips.py
│   ├── explore.py
│   ├── goal_demo.py
│   ├── heat/
│   │   ├── eocM1C3HfQg.json
│   │   ├── H14bBuluwB8.json
│   │   ├── kR8bhkVAgBY.json
│   │   ├── q63Fy0I3iVk.json
│   │   ├── QQV-0OUGxGs.json
│   │   ├── vH1VyUn-sTk.json
│   │   └── XA0QuNTKm1g.json
│   ├── i18n_check.py
│   ├── llm_judge.py
│   ├── moment_spread.py
│   ├── outline_demo.py
│   ├── README.md
│   ├── shot_steadiness.py
│   ├── show_edges.py
│   ├── show_pairs.py
│   ├── speaker_check.py
│   ├── speaker_debug.py
│   ├── speaker_sync.py
│   ├── starts_fair.py
│   └── timing_check.py
├── clipsurge/
│   ├── __init__.py
│   ├── actions.py
│   ├── agent.py
│   ├── analyze.py
│   ├── asd.py
│   ├── assist.py
│   ├── brand.py
│   ├── censor.py
│   ├── chatfacts.py
│   ├── competitors.py
│   ├── comptext.py
│   ├── config.py
│   ├── cover.py
│   ├── extras.py
│   ├── feedback.py
│   ├── fsbrowse.py
│   ├── fx.py
│   ├── game_signals.py
│   ├── insights.py
│   ├── jobs.py
│   ├── learn.py
│   ├── library.py
│   ├── lips.py
│   ├── llm.py
│   ├── loaded.py
│   ├── longform.py
│   ├── mcp_server.py
│   ├── models.py
│   ├── netssl.py
│   ├── osx.py
│   ├── outline.py
│   ├── platforms.py
│   ├── progress.py
│   ├── projects.py
│   ├── relaunch.py
│   ├── remote.py
│   ├── render.py
│   ├── reshare.py
│   ├── semantic.py
│   ├── senses.py
│   ├── server.py
│   ├── settings.py
│   ├── speaker.py
│   ├── themes.py
│   ├── tiktok.py
│   ├── titles.py
│   ├── toolsx.py
│   ├── transfers.py
│   ├── updater.py
│   ├── voice.py
│   ├── watcher.py
│   ├── web.py
│   ├── workload.py
│   ├── youtube.py
│   └── ytchat.py
├── community_server/
│   ├── __init__.py
│   ├── app.py
│   └── upload_export.py
├── dependencies/
│   ├── constraints.txt
│   ├── requirements-gpu.txt
│   ├── requirements-lips.txt
│   ├── requirements-ocr.txt
│   └── requirements.txt
├── deploy/
│   ├── .env.example
│   ├── Caddyfile
│   ├── DEPLOY.md
│   ├── docker-compose.yml
│   ├── Dockerfile
│   ├── sign_update.py
│   └── site.py
├── docs/
│   ├── CONTRIBUTING.md
│   ├── CREDITS.md
│   ├── INSTALL.md
│   ├── PLATFORMS.md
│   ├── PRIVACY.md
│   ├── PROJECT_CONTEXT.md
│   ├── TERMS.md
│   └── USAGE.md
├── GameplayAutomation/
│   ├── config.example.json
│   ├── Connect-YouTube.bat
│   ├── game_presets.py
│   ├── instruction.md
│   ├── README.md
│   ├── run_gameplay.py
│   ├── Run-Nightly.ps1
│   └── youtube_upload.py
├── install.ps1
├── install.sh
├── LICENSE
├── README.md
├── run_cli.py
├── Start-Isolated.ps1
├── start.bat
├── start.sh
├── tests/
│   ├── __init__.py
│   ├── conftest.py
│   ├── pip_check.py
│   ├── smoke_render.py
│   ├── test_core.py
│   ├── test_full_upload_plan.py
│   └── test_video_detection.py
├── uninstall.ps1
└── web/
    ├── activity.js
    ├── app.js
    ├── batch.js
    ├── chat.js
    ├── core.js
    ├── editor.js
    ├── favicon.svg
    ├── i18n.js
    ├── i18n/
    │   ├── ar.json
    │   ├── es.json
    │   ├── hi.json
    │   └── pt.json
    ├── index.html
    ├── insights.js
    ├── learning.js
    ├── loaded.js
    ├── longform.js
    ├── models.js
    ├── outline.js
    ├── overview.js
    ├── picker.js
    ├── platforms.js
    ├── settings.js
    ├── setup.js
    ├── style.css
    ├── surgeai.js
    ├── sysbar.js
    ├── theme.css
    ├── tools.js
    ├── transfers.js
    ├── updater.js
    ├── videoplay.js
    ├── videoset.js
    └── webcampick.js
```

## 4. System Architecture & Data Flow

### Entrypoints and commands

| Entrypoint or command | Purpose |
| --- | --- |
| `python -m clipsurge.server`, `start.bat`, `bash start.sh`, `.\Start-Isolated.ps1` | Launch the desktop app. The standard launchers open the browser. The isolated launcher uses the checkout's venv and sets its runtime and model cache paths. |
| `web/index.html` → `web/app.js` | Load classic scripts in order, initialize status/theme, and route browser hash changes. The UI calls same-origin FastAPI routes. |
| `python run_cli.py <source> [count]` | Create and poll a job directly in-process. It uses the legacy default project argument, so that project must already exist. |
| `python -m clipsurge.mcp_server` | Launch a stdio FastMCP bridge to an already-running desktop HTTP service. |
| `python GameplayAutomation/run_gameplay.py [--input PATH] [--output PATH] [--state PATH] [--minimum-age SEC] [--local-only]` | Windows nightly recording scan, render and optional publish. `--approve-reel PATH` is a separate mode that queues one review-only export for a future run. `Run-Nightly.ps1` captures logs for the documented Windows Task Scheduler invocation. |
| `GameplayAutomation\Connect-YouTube.bat`, `python GameplayAutomation/youtube_upload.py` | Launch the gameplay OAuth setup. The gameplay suite has its own credentials and state, independent of the desktop app. |
| `python AutoHighlights/auto_highlights.py <source> [--long-form]`, `AutoHighlights\Make-Highlights.bat` | Run the standalone Delta Force template-matching exporter. The long-form switch keeps all non-overlapping highlight cuts. |
| `python -m community_server.app` | Launch the contribution and signed-model service. The module entrypoint starts its hourly training loop. |
| `python -m community_server.upload_export <file> <server> [--dry-run]` | Validate and send a saved shareable learning export in batches. |
| `python deploy/site.py <output-dir> [--verify TOKEN]` | Generate static public site and policy pages, optionally including a site-verification field. |
| `python deploy/sign_update.py [--init \| --dry-run]` | Initialize the local update signer, dry-run manifest generation, or publish a signed update via GitHub using the local Git credential helper. |
| `python -m clipsurge.relaunch` | Internal restart helper. Waits for the old service to release its port, then launches the app. |
| `install.ps1 [-Dir PATH] [-Branch NAME] [-Cpu] [-NoLaunch] [-NoShortcut]`, `bash install.sh`, `uninstall.ps1 [-Dir PATH]` | Install/download prerequisites and Python dependencies, or remove the Windows installation. |
| `.github/workflows/checks.yml` | Push to main and manual dispatch. Tests, dependency checks, render smoke, and HTTP smoke run on Windows/macOS/Linux. A second macOS/Linux matrix exercises the real installer and starts/renders the installed app. |
| `python benchmarks/bench.py [--fetch] [--variants LIST] [--signals] [--edges] [--out PATH]` | Benchmark labeled clip selection and detector variants. Other diagnostic entrypoints and positional arguments are listed in the file map. |

### Interactive video pipeline

1. **Trigger.** The browser submits a URL, local path, or multipart upload under a project. Other producers include direct job creation, MCP, OBS stop, the channel watcher, and the reshare tool. `jobs.create` merges app defaults, project defaults, and request overrides, persists the job, and enqueues it on a one-worker executor. Live progress is in memory and the UI polls it.
2. **Get video.** `analyze.ingest` probes with FFprobe and downloads remote sources through yt-dlp. A local source may be kept by reference. Long remote jobs can use save-space ingest, persisting audio and remote metadata. `remote.py` later downloads only needed picture segments and aligns their timing back to source time.
3. **Transcribe.** FFmpeg extracts audio and Faster Whisper creates timed words and segments. Very long sources can be split near quiet points and stages reuse cached artifacts. Code repairs invalid word timing, drops suspect repeats, and can select a stronger model after language detection.
4. **Find moments.** Baseline rank features come from loudness, speech pace, hook terms, project brief overlap, and duration. Optional chat replay, comment timestamps, sound events, motion, OCR, semantic features, visual state, learned weights, and LLM rating influence results where available. Candidates are bounded, deduplicated, and adjusted using transcript and feedback cues. Whole-source clips are supported for reshares and Twitch clips.
5. **Crop, caption, export.** The renderer finds or reuses a webcam region, tracks faces or active speakers when required, and chooses a frame plan. FFmpeg composes output with ASS/SRT captions, optional narration, edits, effects, and branding. Approved clips can be rendered, previewed, or re-rendered, and the job writes a timeline export. Media is served through local file/video routes; library folders provide human-readable links to job directories.
6. **Review and publish.** Users can edit clip bounds, captions, layout, tags, and title, create a clip from the source player, or export files, covers, chapters, and compilations. Immediate uploads use `transfers`; due YouTube uploads use the schedule managed by `extras`. Votes, edits, notes, schedules, and upload results feed local learning or analytics.
7. **Assistant.** `/api/chat` streams plain text from `assist.answer`. Local facts and action dispatch use project/job/transcript state. Optional network lookups and a connected model provide answers and planning. The browser recognizes structured playback/outline markers and hydrates the corresponding player or panel.

### Nightly gameplay pipeline

1. The Windows entrypoint takes a state-directory run lock, loads local JSON configuration and `processed.json`, applies path and fingerprint exclusions, and retries eligible queued uploads. It scans settled recordings by first-level game folder, identifies duplicate or moved recordings using fingerprints, and limits new recordings per run.
2. The renderer acquires the checkout-wide media lock shared with the desktop job pipeline and checks free disk space. Delta Force uses attacker-side feed templates and fight grouping. Fortnite, Genshin Impact, and World War Z can use game-specific OCR cues, with motion/audio fallbacks. Standalone edited files in configured long-form folders enter a separate upload path.
3. Presets create vertical renders and selection metadata. Multi-fight montages may split across Shorts. Weak or unverified selections can be marked for review, and local-only/excluded recordings stay outside automatic publishing. The standalone exporter uses the feed matcher and optional arrow/whoosh montage transitions.
4. The pipeline updates its ledger as it progresses and writes CSV history. With publishing enabled, it respects caps and gates dependent Shorts on the parent full-video ID when full upload is configured. Full uploads reconcile thumbnail and playlist work. Short descriptions can link to the parent full recording. Resumable sessions support retry, and ambiguous outcomes without recoverable state are held for review.

### Community and update paths

- Local learning records feed a local rank model. Explicit opt-in permits an anonymous numeric batch to reach the community server. The service validates schema and owner quotas, fits weighted coefficients with thresholds and owner weight caps, signs the result, and serves it to clients for verification.
- The update service checks GitHub. Git checkouts use fast-forward-only updates. ZIP installations verify an Ed25519 manifest and per-file hashes and check Python syntax before replacement. An update can refresh dependencies and restart the local service.

### Desktop HTTP routes

Methods below come from the decorators in `clipsurge/server.py`. FastAPI also provides `/openapi.json`, `/docs`, `/docs/oauth2-redirect`, and `/redoc`. The final mount serves `GET` and `HEAD` for `/` and static files. Browser routes are `#/projects`, `#/overview`, `#/transfers`, `#/tools`, `#/settings`, `#/p/{pid}?tab=...`, and `#/p/{pid}/v/{jid}?clip=...`.

| Methods | Path |
| --- | --- |
| GET, POST | `/api/settings` |
| POST | `/api/ai/test` |
| GET | `/api/hw` |
| GET | `/api/setup/plan` |
| GET | `/api/models/speech` |
| POST | `/api/models/download` |
| POST | `/api/models/speech/delete` |
| GET | `/api/models/downloads` |
| GET | `/api/models/hf/search` |
| GET | `/api/models/hf/files` |
| GET | `/api/models/local` |
| GET | `/api/models/plan` |
| POST | `/api/models/import` |
| GET | `/api/models/import/suggest` |
| POST | `/api/models/local/run` |
| POST | `/api/models/local/stop` |
| POST | `/api/models/local/delete` |
| GET | `/api/status` |
| GET | `/api/update` |
| GET | `/api/update/status` |
| POST | `/api/update/apply` |
| POST | `/api/restart` |
| GET | `/api/storage` |
| POST | `/api/open-folder` |
| GET | `/api/memory` |
| GET | `/api/models/loaded` |
| POST | `/api/models/offload` |
| POST | `/api/models/unload` |
| POST | `/api/stop` |
| GET | `/api/jobs/{jid}/local_media` |
| GET, POST | `/api/themes` |
| GET | `/api/themes/fonts` |
| PUT, DELETE | `/api/themes/{tid}` |
| GET | `/api/activity` |
| GET, POST | `/api/jobs` |
| GET, POST | `/api/projects` |
| GET, POST, DELETE | `/api/projects/{pid}` |
| POST | `/api/projects/{pid}/videos` |
| POST | `/api/jobs/{jid}/range` |
| POST | `/api/projects/{pid}/upload` |
| DELETE, GET | `/api/jobs/{jid}` |
| POST | `/api/jobs/{jid}/refind` |
| GET | `/api/jobs/{jid}/energy` |
| GET | `/api/jobs/{jid}/words` |
| GET | `/api/jobs/{jid}/frame` |
| GET | `/api/jobs/{jid}/clips/{cid}/poster` |
| GET | `/api/jobs/{jid}/thumb` |
| GET | `/api/fs/roots` |
| GET | `/api/fs` |
| GET | `/api/fs/thumb` |
| POST | `/api/jobs/{jid}/resume` |
| POST | `/api/jobs/{jid}/cancel` |
| POST, DELETE | `/api/jobs/{jid}/clips/{cid}` |
| POST, GET | `/api/jobs/{jid}/clips/{cid}/preview` |
| GET | `/api/jobs/{jid}/chapters` |
| POST, GET | `/api/jobs/{jid}/bestof` |
| POST | `/api/jobs/{jid}/clips/{cid}/cover` |
| POST | `/api/jobs/{jid}/batch` |
| GET | `/api/jobs/{jid}/zip` |
| POST | `/api/jobs/{jid}/clips/{cid}/vote` |
| POST | `/api/jobs/{jid}/clips/{cid}/note` |
| POST | `/api/jobs/{jid}/clips/{cid}/redo` |
| POST | `/api/jobs/{jid}/clips/{cid}/redo/undo` |
| GET | `/api/learning` |
| POST | `/api/learning/reset` |
| GET | `/api/learning/export` |
| POST | `/api/learning/import` |
| POST | `/api/learning/open-folder` |
| GET | `/api/learning/preview` |
| POST | `/api/learning/contribute` |
| POST | `/api/learning/pull` |
| POST | `/api/learning/forget` |
| POST | `/api/jobs/{jid}/render` |
| POST | `/api/jobs/{jid}/rerender-all` |
| POST | `/api/jobs/{jid}/webcam` |
| POST | `/api/jobs/{jid}/redo` |
| POST | `/api/jobs/{jid}/override` |
| POST | `/api/jobs/{jid}/narration` |
| GET | `/api/jobs/{jid}/search` |
| POST | `/api/jobs/{jid}/clips` |
| POST | `/api/jobs/{jid}/clips/{cid}/schedule` |
| GET | `/api/schedule` |
| GET, POST | `/api/tools/schedule` |
| POST | `/api/tools/schedule/{sid}/move` |
| POST | `/api/tools/schedule/{sid}/retry` |
| DELETE | `/api/tools/schedule/{sid}` |
| GET | `/api/tools/clips` |
| POST | `/api/tools/titles` |
| GET | `/api/tools/results` |
| POST | `/api/tools/crosspost` |
| POST | `/api/tools/open` |
| POST | `/api/tools/reshare/hunt` |
| POST | `/api/tools/reshare` |
| GET | `/api/tools/trend/words` |
| POST | `/api/tools/trend` |
| GET, POST | `/api/tools/brand` |
| POST | `/api/tools/brand/logo` |
| POST | `/api/tools/brand/bumper/{which}` |
| POST | `/api/tools/brand/ad` |
| DELETE | `/api/tools/brand/ad/{aid}` |
| DELETE | `/api/tools/brand/{what}` |
| GET | `/api/tools/brand/preview` |
| GET, POST | `/api/tools/watch` |
| POST | `/api/tools/watch/check` |
| POST | `/api/tools/watch/{wid}/pause` |
| DELETE | `/api/tools/watch/{wid}` |
| GET | `/api/tools/competitors` |
| POST | `/api/tools/competitors/refresh` |
| POST | `/api/tools/competitors/add` |
| POST | `/api/tools/competitors/{cid}/accept` |
| DELETE | `/api/tools/competitors/{cid}` |
| POST | `/api/tools/competitors/use` |
| GET | `/api/youtube` |
| POST | `/api/youtube/client` |
| POST | `/api/youtube/disconnect` |
| POST | `/api/youtube/connect` |
| GET | `/api/chat/tips` |
| POST | `/api/chat` |
| GET | `/api/platforms` |
| GET | `/api/platforms/{p}/risk` |
| POST | `/api/platforms/{p}/ack` |
| GET | `/api/tiktok` |
| POST | `/api/tiktok/client` |
| POST | `/api/tiktok/connect` |
| POST | `/api/tiktok/disconnect` |
| GET | `/api/insights` |
| GET | `/api/insights/trending` |
| GET | `/api/jobs/{jid}/clips/{cid}/tags` |
| POST | `/api/jobs/{jid}/clips/{cid}/upload` |
| GET, DELETE | `/api/uploads` |
| POST | `/api/uploads/{uid}/cancel` |
| POST | `/api/downloads/clip` |
| DELETE | `/api/downloads/video/{jid}` |
| DELETE | `/api/downloads/videos` |
| DELETE, GET | `/api/downloads` |
| POST | `/api/obs/start` |
| POST | `/api/obs/stop` |
| GET | `/api/jobs/{jid}/outline` |
| POST | `/api/jobs/{jid}/outline/redo` |
| GET, HEAD | `/api/jobs/{jid}/source-video` |
| GET | `/files/{jid}/{path:path}` |

### Community HTTP routes

The community service has the same default FastAPI documentation routes.

| Methods | Path |
| --- | --- |
| GET | `/healthz` |
| GET | `/v1/pubkey` |
| GET | `/v1/stats` |
| POST | `/v1/contribute` |
| DELETE | `/v1/mine` |
| POST | `/v1/train` |
| GET | `/v1/model` |

### MCP tools

`list_projects`, `create_project`, `add_videos`, `set_brief`, `refind_moments`, `create_job`, `list_jobs`, `get_job`, `search_moments`, `add_clip`, `render_pending`, and `upload_to_youtube`.

## 5. Data Models & Schemas

### Desktop records

| Record and storage | Key fields and relationships |
| --- | --- |
| Project, `data/projects/{pid}/project.json` | `id`, `name`, `description`, `created`, `brief`, `defaults`. The brief contains `ideas[]`, `avoid[]`, and `prompt`. Defaults cover mode, count, clip duration limits, layout, captions, language, speech model, and censoring. Project membership is represented by `job.project`. |
| Job, `data/jobs/{jid}/job.json` | `id`, `project`, `source`, `title`, `state`, `stage`, `error`, `log[]`, `settings`, `brief`, `info`, `clips[]`; processing adds `video` or `sound`/`light`, source metadata, webcam box, timings, and optional override fields. States include queued, running, interrupted, done, error, and cancelled. Per-process `Tracker` and preview state supply substep progress, notes, current render progress, and draft output. |
| Clip, nested inside a job | Job-scoped integer `id`, `start`/`end` in source seconds, `score`, `title`, `tags[]`, transcript `text`, `visual`, `idea`, numeric `feat[]`, `why`, `lang`, `mode`, `approved`, and render `status`. Optional data includes `edit`, `caption_style`, `layout_note`, `layout_used`, relative `file`, revision `rev`, credit, hook, and applied effects. |
| Transcript and source artifacts, job directory | `transcript.json` holds `language`, `model`, requested language, segment rows `{s,e,text}`, and word rows `{w,s,e}` with second-based offsets. Job files can include WAV, source/media metadata and references, chat data, cached NumPy signal arrays, ASS/SRT, clip MP4s, and OTIO timeline data. |
| Settings, `data/settings.json` | Recursive defaults plus user overrides. Groups cover clipping, features, hardware/memory, transcription, video, edit look, AI providers and role selection, narration, censoring, SurgeAI, browser presentation, learning, YouTube, and OBS. Provider records identify type, enabled state, base URL, model, and credential fields. Public settings are masked by `settings.public`. |
| Uploads and schedule, `data/transfers.json` and `data/schedule.json` | Transfer records associate a transfer ID with job/clip, platform, requested metadata, state, progress, error, and provider result. Schedule items refer to a job and clip by ID and track due time, ID, state, and result/error for later upload or retry. Clip-download history lives alongside upload history. |
| Channel watcher, `data/watch.json` | Entry `id`, YouTube `channel`, `name`, destination `project`, duration limits, `since`, `seen[]`, `paused`, queued count, last check and last video, and error. State includes a bounded log. |
| Learning and feedback, `data/learning/` by default | Local events store `t,p,j,c,a,f,lang,mode` (time, project, job, clip, action, features, language, mode). Feedback records give editing/rerank context. Backups and snapshots support restore and preserve results over deletion. Schema 3 features are loud peak/mean, hype words, speech pace, hook, goal tags/text, length, chat/OCR, semantic interest/goal, sound event, and motion. Older vectors can be padded. |
| Auxiliary desktop state | JSON or filesystem stores back branding assets and ad options, clip themes, matched competitors and text-model outputs, analytics snapshots, platform acknowledgements, model downloads and cache data, chat state, assistant preferences, and the symlink/junction library. |

`clipsurge/server.py` defines boundary models with Pydantic. `ProjectIn` takes name, description, brief and defaults. `AddVideos` and the multipart handlers accept inputs for a project. `ClipEdit` accepts optional bounds, title, approval, caption style, layout note, and edit map; `NewClip` creates a bounded clip. `ChatIn` includes scope, ID, optional clip, and message history. `UploadBody` handles platform, privacy, tags, description and acknowledgement fields. Other request models cover model download/import/run, range, batch, chapters/best-of controls via route inputs, cover, clip feedback, webcam, pipeline redo, job override, schedules, watcher options, account connection, branding and tools. Several handlers accept plain dictionaries or form fields. The browser uses matching plain JavaScript objects.

### Gameplay records

- `GameplayAutomation/config.json` is local. The template exposes `youtube_privacy`, `max_recordings_per_run`, and `preview_only`. Code also recognizes `never_upload`, `upload_full_video`, `full_video_privacy`, `full_video_playlist`, `long_form_playlist`, `long_form_folders`, `daily_upload_attempt_limit`, `max_shorts_per_day`, and `max_full_uploads_per_day`.
- `state/processed.json` maps recording identities to version/fingerprint, source path, date, game, preset, video type, reel path and digest, status, review/exclusion state, provider IDs, and upload/retry checkpoints. Split Shorts link to their parent via `recording_key`. `_meta` tracks exclusions and daily counters including Pacific-day upload attempts. Files can be relocated by fingerprint, and a replacement at the same path can have a separate record.
- Exports have `source.json` with the source, game, selection/preset metadata, source timestamps, and evidence or reason where provided. Review CSVs expose candidate selection. `state/upload-history.csv` is a human-facing ledger derived from persisted state.

### Community records

- SQLite `rec` comprises `id INTEGER PRIMARY KEY`, `owner TEXT`, `day INTEGER`, `f TEXT` (JSON vector), `y INTEGER`, `w REAL`, `lang TEXT`, and `mode TEXT`, with an index on owner. The owner is a pseudonymous client identifier. `Batch` contains a version under the alias `schema`, ordered feature names, owner and `records[]`. `Rec` contains vector, binary label, weight, language and mode. `Who` identifies an owner for deletion.
- The signed model JSON contains `version`, `features`, `w`, `b`, `n`, `contributors`, `auc`, `trained`, and `sig`. The signing file is local to the service.

## 6. Core Module & File Map

### Python desktop package

Internal import filenames in this subsection are relative to `clipsurge/`. Imports can be deferred inside a function.

- `clipsurge/actions.py` — Parses supported clip and video edit commands and applies mutations or dispatches to render/export helpers. Key symbols include `handle`, `do_title`, `do_length`, `do_captions`, `do_crop`, `video_level`. Internal imports include `agent.py`, `cover.py`, `fx.py`, `insights.py`, `jobs.py`, `llm.py`, `longform.py`, `settings.py`, `web.py`.
- `clipsurge/agent.py` — Tracks assistant undo snapshots and preferences, chains operations, and plans or routes scope-specific commands. Key symbols include `tracked`, `undo`, `plan`, `run_chain`, `handle_project`, `handle_video`. Internal imports include `actions.py`, `assist.py`, `chatfacts.py`, `config.py`, `jobs.py`, `llm.py`, `server.py`.
- `clipsurge/analyze.py` — Ingests local/remote media, extracts audio, transcribes, and ranks/refines highlight candidates. Key symbols include `probe`, `ingest`, `transcribe`, `repair_word_times`, `audio_energy`, `find_moments`, `complete_point`, `snap_clip`. Internal imports include `competitors.py`, `comptext.py`, `config.py`, `extras.py`, `feedback.py`, `insights.py`, `learn.py`, `llm.py`, `models.py`, `progress.py`, `remote.py`, `semantic.py`, `settings.py`.
- `clipsurge/asd.py` — Runs visual/audio active-speaker inference with downloaded ONNX models and aligned face/audio features. Key symbols include `ensure`, `mfcc`, `sound`, `crops`, `score`, `talk`. Internal imports include `config.py`, `netssl.py`.
- `clipsurge/assist.py` — Builds project/video context and streams grounded answers, comparisons, clip actions, and playback markers. Key symbols include `build`, `answer`, `find_phrase`, `passages`, `do_clip`, `play_command`. Internal imports include `actions.py`, `agent.py`, `analyze.py`, `censor.py`, `chatfacts.py`, `config.py`, `insights.py`, `jobs.py`, `llm.py`, `outline.py`, `projects.py`, `server.py`, `settings.py`, `titles.py`, `web.py`.
- `clipsurge/brand.py` — Stores logos, bumpers and ad assets and composes branded renders while shifting subtitle timing. Key symbols include `cfg`, `update`, `set_logo`, `set_bumper`, `add_ad`, `pick_ad`, `shift_srt`, `apply`, `preview`. Internal imports include `config.py`, `osx.py`, `render.py`.
- `clipsurge/censor.py` — Masks configured language in text and identifies spoken intervals or narration text for filtering. Key symbols include `is_curse`, `mask_text`, `spoken`, `narration_text`, `enabled`. Internal imports include `settings.py`.
- `clipsurge/chatfacts.py` — Answers local data questions and parses time, media references, upload intents, and scheduling confirmations. Key symbols include `handle`, `facts`, `transcript_facts`, `scope_facts`, `parse_when`, `schedule_confirm`. Internal imports include `agent.py`, `analyze.py`, `assist.py`, `censor.py`, `extras.py`, `insights.py`, `jobs.py`, `library.py`, `projects.py`, `youtube.py`.
- `clipsurge/competitors.py` — Discovers and evaluates channels against the user's content and exposes optional competitor hints. Key symbols include `discover`, `refresh`, `add`, `promote`, `view`, `learn`, `hints`. Internal imports include `comptext.py`, `config.py`, `projects.py`, `settings.py`, `youtube.py`.
- `clipsurge/comptext.py` — Collects caption text, builds lexical/semantic features and evaluates and applies a competitor-derived ridge model. Key symbols include `parse_json3`, `collect`, `features`, `loco`, `train`, `report`, `score`. Internal imports include `config.py`, `semantic.py`.
- `clipsurge/config.py` — Resolves repo and data locations plus ffmpeg/ffprobe and checks support for caption rendering. Key symbols include `ROOT`, `DATA`, `JOBS`, `WEB`, `FFMPEG`, `FFPROBE`, `ffmpeg_can_caption`.
- `clipsurge/cover.py` — Finds a cover frame and renders a shaped thumbnail/title overlay. Key symbols include `best_time`, `make`. Internal imports include `config.py`, `fx.py`, `jobs.py`, `osx.py`, `remote.py`, `render.py`.
- `clipsurge/extras.py` — Combines replay chat, viewer comment and OCR features with subtitle/timeline export, OBS control, transcript search and YouTube scheduling. Key symbols include `chat_signal`, `classify_ocr_lines`, `ocr_events`, `write_srt`, `write_otio`, `obs_start`, `obs_stop`, `search`, `sched_add`, `sched_loop`. Internal imports include `analyze.py`, `config.py`, `game_signals.py`, `insights.py`, `jobs.py`, `llm.py`, `progress.py`, `render.py`, `reshare.py`, `settings.py`, `youtube.py`, `ytchat.py`.
- `clipsurge/feedback.py` — Classifies clip notes and applies learned edge bias or redo/undo with guardrails. Key symbols include `record`, `classify`, `edge_bias`, `plan_redo`, `redo`, `undo`. Internal imports include `analyze.py`, `config.py`, `jobs.py`, `learn.py`, `llm.py`.
- `clipsurge/fsbrowse.py` — Lists server-local roots and media and generates thumbnail data for browser pickers. Key symbols include `roots`, `listdir`, `thumb`. Internal imports include `config.py`.
- `clipsurge/fx.py` — Plans silence/filler cuts, caption embellishments, hooks, translation and B-roll for output renders. Key symbols include `look`, `jumpcut_plan`, `build_jumpcut`, `make_hook`, `translate_words`, `broll_sources`, `decorate`. Internal imports include `config.py`, `llm.py`, `osx.py`, `settings.py`.
- `clipsurge/game_signals.py` — Normalizes OCR text and recognizes menu, defeat, and game result patterns shared by desktop and nightly detection. Key symbols include `visible_text`, `is_menu`, `game_result`.
- `clipsurge/insights.py` — Records YouTube performance over time and builds reports, trend hints and metadata suggestions. Key symbols include `refresh`, `views_at`, `board`, `analyse`, `trending`, `suggest`, `start_background`. Internal imports include `config.py`, `jobs.py`, `settings.py`, `transfers.py`, `youtube.py`.
- `clipsurge/jobs.py` — Owns persisted jobs, queueing, restart/cancel/rerun, transcript and signal orchestration, and render/preview state. Key symbols include `create`, `load`, `save`, `update`, `resume`, `refind`, `redo`, `run_job`, `render_all`, `preview`, `rerender`. Internal imports include `analyze.py`, `censor.py`, `config.py`, `extras.py`, `learn.py`, `library.py`, `llm.py`, `progress.py`, `projects.py`, `remote.py`, `render.py`, `senses.py`, `settings.py`, `workload.py`.
- `clipsurge/learn.py` — Records preferences and results, trains and applies ranking models, backs up data and gates community exchange. Key symbols include `log_event`, `fit`, `auc`, `model`, `apply`, `export_bundle`, `import_bundle`, `payload`, `contribute`, `pull`, `forget`. Internal imports include `config.py`, `feedback.py`, `insights.py`, `jobs.py`, `settings.py`.
- `clipsurge/library.py` — Mirrors job/project folders with stable human-readable directory links and refreshes the mirror asynchronously. Key symbols include `project_dir`, `sync`, `sync_async`. Internal imports include `config.py`, `jobs.py`, `osx.py`, `projects.py`.
- `clipsurge/lips.py` — Measures talking-mouth landmarks via optional MediaPipe and exposes a smoothed lip signal. Key symbols include `available`, `ensure`, `measure`, `envelope`, `talk`. Internal imports include `config.py`, `netssl.py`.
- `clipsurge/llm.py` — Selects providers by role, probes connectivity, streams completions and parses structured JSON outputs. Key symbols include `provider`, `list_models`, `test`, `model_id`, `stream_chat`, `chat_json`. Internal imports include `settings.py`.
- `clipsurge/loaded.py` — Reports live model/resource state and offloads models or runtimes on demand. Key symbols include `listing`, `offload`. Internal imports include `analyze.py`, `jobs.py`, `models.py`, `settings.py`.
- `clipsurge/longform.py` — Generates chapters and best-of plans from existing data and creates compilations asynchronously. Key symbols include `chapter_list`, `chapters`, `bestof_plan`, `bestof`, `bestof_status`. Internal imports include `config.py`, `jobs.py`, `outline.py`, `render.py`.
- `clipsurge/mcp_server.py` — Exposes FastMCP stdio tools that translate agent operations to HTTP calls on the desktop app. Key symbols include `mcp`, `list_projects`, `create_project`, `create_job`, `upload_to_youtube`.
- `clipsurge/models.py` — Probes hardware, manages speech and GGUF downloads/imports, estimates memory and starts/stops a local llama.cpp server. Key symbols include `hardware`, `choose_whisper`, `speech_catalog`, `download_speech`, `hf_search`, `import_folder`, `plan_llm`, `install_runtime`, `run_local`, `stop_local`. Internal imports include `config.py`, `osx.py`, `settings.py`.
- `clipsurge/netssl.py` — Builds a TLS context using system trust with a fallback. Key symbols include `context`.
- `clipsurge/osx.py` — Implements platform-specific background processes, filesystem links, file revealing, venv paths, fonts and memory queries. Key symbols include `bg`, `reveal`, `open_file`, `memory`, `font`, `link_dir`, `venv_python`, `exe`.
- `clipsurge/outline.py` — Runs cached, per-language transcript outlines and exposes async status and redo. Key symbols include `status`, `redo`, `lang_of`. Internal imports include `analyze.py`, `jobs.py`, `llm.py`.
- `clipsurge/platforms.py` — Reports publishing rules, records acknowledgements and derives account risk indicators from recent activity. Key symbols include `public`, `risk`, `acknowledged`, `acknowledge`, `to_markdown`. Internal imports include `config.py`, `transfers.py`.
- `clipsurge/progress.py` — Defines cancellable per-job progress with substeps and per-clip state. Key symbols include `Cancelled`, `Tracker`, `fmt_bytes`, `fmt_time`.
- `clipsurge/projects.py` — Persists named projects and normalizes editorial briefs and defaults, including repair of legacy Inbox assignments. Key symbols include `create`, `get`, `update`, `delete`, `all_projects`, `ensure_inbox`. Internal imports include `config.py`, `library.py`.
- `clipsurge/relaunch.py` — Waits for the previous process to release the port and starts a replacement server process. Key symbols include `port_busy`.
- `clipsurge/remote.py` — Implements save-space selection, remote URL refresh, frame/piece retrieval, temporary media, and local/source time alignment. Key symbols include `wanted`, `resolve`, `stream`, `frame`, `piece`, `sync_offset`, `shifted`, `clean`. Internal imports include `config.py`, `jobs.py`, `render.py`, `settings.py`.
- `clipsurge/render.py` — Finds webcam/face layout and builds the FFmpeg render including crop, captions, normalization, narration, and configured effects. Key symbols include `detect_webcam`, `track_faces`, `smooth_path`, `write_ass`, `render_clip`. Internal imports include `brand.py`, `censor.py`, `config.py`, `extras.py`, `fx.py`, `reshare.py`, `settings.py`, `speaker.py`, `themes.py`.
- `clipsurge/reshare.py` — Searches for attributed Creative Commons sources, creates whole-clip jobs and applies source credit. Key symbols include `is_cc`, `hunt`, `credit_of`, `start`, `with_credit`, `burn`. Internal imports include `config.py`, `jobs.py`, `osx.py`, `render.py`.
- `clipsurge/semantic.py` — Loads multilingual embeddings and estimates text interest or similarity to project goals. Key symbols include `available`, `embed`, `interest`, `goal_match`. Internal imports include `config.py`.
- `clipsurge/senses.py` — Computes sound events and visual motion/state features used by highlight selection. Key symbols include `sounds`, `motion`, `analyze_frames`, `visual_states`. Internal imports include `config.py`.
- `clipsurge/server.py` — Defines desktop request models and HTTP handlers, mounts static assets and starts background routines. Key symbols include `app`, `ProjectIn`, `ClipEdit`, `ChatIn`, `UploadBody`. Internal imports include `agent.py`, `analyze.py`, `assist.py`, `brand.py`, `competitors.py`, `config.py`, `cover.py`, `extras.py`, `feedback.py`, `fsbrowse.py`, `insights.py`, `jobs.py`, `learn.py`, `library.py`, `llm.py`, `loaded.py`, `longform.py`, `models.py`, `osx.py`, `outline.py`, `platforms.py`, `projects.py`, `remote.py`, `render.py`, `reshare.py`, `settings.py`, `themes.py`, `tiktok.py`, `titles.py`, `toolsx.py`, `transfers.py`, `updater.py`, `watcher.py`, `youtube.py`.
- `clipsurge/settings.py` — Merges settings with defaults and masks/preserves credential fields for browser round trips. Key symbols include `get`, `save`, `public`, `DEFAULTS`. Internal imports include `config.py`.
- `clipsurge/speaker.py` — Plans stable active-speaker framing using face tracking, diarization, audiovisual scores and fallback cues. Key symbols include `analyse`, `fake_faces`, `decide`, `match_voices`, `decide_voice`, `decide_lips`, `steady`, `crop_for`, `plan`. Internal imports include `asd.py`, `config.py`, `lips.py`, `render.py`, `voice.py`.
- `clipsurge/themes.py` — Supplies built-in and custom clip theme presets, validation and render styles. Key symbols include `builtins`, `all_themes`, `clean`, `save`, `delete`, `style_for`, `fonts`. Internal imports include `config.py`, `render.py`.
- `clipsurge/tiktok.py` — Manages local TikTok account connection and the Content Posting flow. Key symbols include `state`, `save_client`, `connect`, `disconnect`, `creator_info`, `upload`. Internal imports include `youtube.py`.
- `clipsurge/titles.py` — Builds candidate title context and generates ideas for a clip/topic. Key symbols include `context`, `suggest`. Internal imports include `competitors.py`, `insights.py`, `jobs.py`, `llm.py`.
- `clipsurge/toolsx.py` — Builds posting-result summaries, cross-post bundles and transcript trend matches. Key symbols include `results`, `findings`, `build`, `trend_words`, `trend_match`. Internal imports include `analyze.py`, `competitors.py`, `config.py`, `insights.py`, `jobs.py`, `reshare.py`.
- `clipsurge/transfers.py` — Records upload/download activity and dispatches cancelable background publishing to the selected provider. Key symbols include `start_upload`, `cancel`, `list_uploads`, `log_clip_download`, `clear`. Internal imports include `config.py`, `jobs.py`, `reshare.py`, `tiktok.py`, `youtube.py`.
- `clipsurge/updater.py` — Checks GitHub for updates and applies fast-forward Git or verified signed ZIP updates. Key symbols include `check`, `verify_manifest`, `tree_hashes`, `check_tree`, `latest_signed`, `status`, `apply`. Internal imports include `config.py`, `netssl.py`.
- `clipsurge/voice.py` — Extracts speaker embeddings, clusters speech spans and maps diarization to frame-level signals. Key symbols include `ensure`, `fbank`, `embed`, `windows`, `cluster`, `diarize`, `frames`. Internal imports include `config.py`, `netssl.py`.
- `clipsurge/watcher.py` — Polls channel feeds and queues eligible newly posted videos into projects with duplicate and pause handling. Key symbols include `resolve`, `feed`, `add`, `check_one`, `check_all`, `pause`, `remove`, `start`. Internal imports include `config.py`, `jobs.py`, `netssl.py`, `projects.py`.
- `clipsurge/web.py` — Provides optional public lookup, article extraction, trends and web context for assistant answers. Key symbols include `enabled`, `suggestions`, `search`, `page_text`, `lookup`, `context`, `trend_answer`. Internal imports include `insights.py`, `netssl.py`, `settings.py`.
- `clipsurge/workload.py` — Serializes heavy jobs across processes in one checkout and estimates disk headroom before rendering. Key symbols include `media_worker`, `check_render_space`.
- `clipsurge/youtube.py` — Stores desktop OAuth state, publishes clips and reads channel/video statistics. Key symbols include `state`, `can_read`, `save_client`, `connect`, `disconnect`, `upload`, `channel_stats`, `videos_stats`. Internal imports include `config.py`.
- `clipsurge/ytchat.py` — Fetches and normalizes YouTube replay chat with optional targeted time ranges. Key symbols include `download`.
- `clipsurge/__init__.py` — Package marker.

### Gameplay, community and deployment

- `AutoHighlights/auto_highlights.py` — Detects and confirms repeated kill-feed matches with OpenCV, loads HUD templates, and exports single or concatenated MP4s with optional transitions and whooshes. Key symbols include `detect`, `update_feed_tracks`, `load_feed_templates`, `arrow_filter`, `export`, and `main`. It uses `clipsurge/workload.py`.
- `AutoHighlights/Make-Highlights.bat` — Wrapper for the standalone Python exporter. Template PNGs depend on the source HUD layout.
- `GameplayAutomation/run_gameplay.py` — Implements scanning, per-recording analysis, ledger operations, publishing order, retry/review policy, and the Windows CLI. Key symbols include `file_fingerprint`, `reel_digest`, `general_candidates`, `run_recording`, `write_history_csv`, `save_state`, `run_nightly`, and `main`. It uses `game_presets.py`, `youtube_upload.py`, `AutoHighlights/auto_highlights.py`, and `clipsurge/workload.py`.
- `GameplayAutomation/game_presets.py` — Builds game-specific plans for Delta Force, Genshin Impact, World War Z, Fortnite, and fallback input. Key symbols include `delta_force_reels`, `render_delta_force`, `genshin_cues`, `world_war_z_results`, `fortnite_eliminations`, `plan`, and `render`. It uses `clipsurge/game_signals.py` and `clipsurge/workload.py`.
- `GameplayAutomation/youtube_upload.py` — Wraps gameplay OAuth, upload sessions, failure classification, full-video thumbnail/playlist work and publishing metadata. Key symbols include `authorize`, `UploadTransport`, `send_video`, `upload_failure`, `build_thumbnail`, `upload_full_video`, and `upload`. API inputs come from the gameplay runner and reel metadata.
- `GameplayAutomation/Run-Nightly.ps1` and `GameplayAutomation/Connect-YouTube.bat` — Invoke the runner and OAuth entrypoint respectively with the root venv.
- `GameplayAutomation/config.example.json`, `GameplayAutomation/README.md`, and `GameplayAutomation/instruction.md` — Define the starter settings shape and explain placing recordings, choosing local-only/review mode, and publishing.
- `community_server/app.py` — Defines `app`, `Rec`, `Batch`, `Who`, contribution/query handlers, and `train`. It uses `clipsurge/learn.py` for schema names, fitting and scoring, with SQLite persistence and Ed25519 signing.
- `community_server/upload_export.py` — Its `main` reads an anonymous export and sends batches over HTTP to the contribution route. `community_server/__init__.py` marks the package.
- `deploy/site.py` — Renders a small public site and policy pages from repository text via `md`, `page`, and `build`. Reads repository documentation.
- `deploy/sign_update.py` — Builds and signs update manifests and can publish a release. Key functions include `hashes_of_zip` and `main`. It uses `clipsurge/updater.py` for verification and `clipsurge/netssl.py` for TLS.
- `deploy/Dockerfile`, `deploy/docker-compose.yml`, `deploy/Caddyfile`, and `deploy/.env.example` — Build the reduced community image and run it behind Caddy with persistent data and automatic TLS. The example identifies the deployment variables.
- `install.ps1`, `install.sh`, and `uninstall.ps1` — Manage the per-platform installation. Installers resolve Python, FFmpeg, and dependencies from the requirements and constraints files, then invoke the launchers.
- `start.bat`, `start.sh`, and `Start-Isolated.ps1` — Launch the local service using the workspace venv. `run_cli.py` calls `clipsurge/jobs.py` directly and prints status and clip information.
- `.github/workflows/checks.yml` — Uses the manifests, installers, and test tools to check three OS families. The HTTP smoke covers status, setup planning and static HTML delivery.

### Browser entrypoints and features

The scripts share a single page and global helpers.

| File | Responsibility and key symbols | Collaborators |
| --- | --- | --- |
| `web/index.html` | App shell, navigation, assets and classic script load order. | `app.js`, all loaded scripts, `style.css`, `theme.css` |
| `web/app.js` | Hash routing, projects and video views, state polling and clip card actions. `route`, `projectsView`, `projectView`, `videoView`, `paint`, `edit`. | `core.js`, `editor.js`, `picker.js`, `videoplay.js`, view scripts and desktop API |
| `web/core.js` | DOM lookup, Fetch helpers, incremental DOM updates, modal/toast controls, icons and tag inputs. `api`, `jget`, `post`, `morphInto`, `modal`, `makeTags`. | Browser DOM and Fetch; shared by the feature scripts |
| `web/activity.js` | Activity tray and polling for jobs, uploads, previews and schedule. `activityKick`. | `core.js`, `/api/activity` |
| `web/batch.js` | Bulk selection, style/edit/delete actions, and ZIP download. `btToggle`, `btDo`, `btZip`, `btStyle`. | `core.js`, `app.js`, batch routes |
| `web/chat.js` | Scope-aware chat panel, incremental stream rendering and playback/outline markers. | `app.js`, `surgeai.js`, `outline.js`, `/api/chat` |
| `web/editor.js` | Existing clip editor, timing and preview, captions/crop/audio/FX controls and cover workflow. `openEditor`. | `core.js`, `app.js`, picker helpers and clip preview/cover/edit routes |
| `web/i18n.js`, `web/i18n/{ar,es,hi,pt}.json` | Installs UI translation and DOM updates and serves translations with placeholders. `setUiLang`, `uiLang`, `t`. | HTML/DOM, settings and static locale files |
| `web/insights.js` | Results, trends and upload dialog. `perfRefresh`, `trendBox`, `uploadDialog`. | `core.js`, `platforms.js`, transfers and insights routes |
| `web/learning.js` | Learning tools, votes, clip score explanations and review. `renderLearning`, `voteClip`, `paintWhy`, `reviewClips`. | `core.js`, `app.js`, settings, learning and job routes |
| `web/loaded.js` | Loads memory/model information and wires offload actions. `renderLoaded`, `off`, `ldTick`. | `core.js`, `settings.js`, resource/model APIs |
| `web/longform.js` | Chapters and best-of generation UI and progress. `lfInit`, `lfChapters`, `lfBestof`. | `core.js`, `app.js`, long-form job routes |
| `web/models.js` | Hardware-aware model hub and download/import/runtime controls. `renderModelHub`, `mhLoad`, `mhTick`, `drawSpeech`, `drawLocal`. | `core.js`, `picker.js`, `settings.js`, model APIs |
| `web/outline.js` | Outline hydration and source-moment playback including remote player and manual clipping. `hydrateOutlines`, `autoOpenPlay`, `playMoment`. | `core.js`, `chat.js`, job outline/media routes |
| `web/overview.js` | Workspace statistics and activity view. `overviewView`, `ovHtml`. | `core.js`, `app.js`, job and activity APIs |
| `web/picker.js` | Local filesystem file and folder dialogs. `pickFiles`, `pickFolder`. | `core.js`, filesystem routes |
| `web/platforms.js` | Platform rules and TikTok account UI. `platformRules`, `platFill`, `ttDraw`. | `core.js`, `settings.js`, risk, acknowledgement and TikTok routes |
| `web/settings.js` | Preferences navigation, editable provider settings, accounts, defaults and theming. `loadSettings`, `renderSettings`, `saveSettings`, `ytConnect`. | `core.js`, `app.js`, models/platforms/learning scripts and settings APIs |
| `web/setup.js` | First-run plan and model setup wizard. `setupWizard`. | `core.js`, `models.js`, setup and download APIs |
| `web/surgeai.js` | Animated assistant figure and status feedback. `surgeBot`, `botState`, `surgeBotSim`. | `chat.js`, browser animation APIs |
| `web/sysbar.js` | Header resource monitors and model offload popup. `fitHeader`. | `core.js`, memory and model APIs |
| `web/tools.js` | Calendar, watches, competitors, title lab, results, cross-posts, trend search, branding and reshare views. `toolsView`, `calWire`, `watchLoad`, `brandLoad`. | `core.js`, `app.js`, picker and publishing helpers, tools routes |
| `web/transfers.js` | Transfer tray and history, polling, cancel and clear actions. `transfersView`, `upPoll`, `upCancel`. | `core.js`, `app.js`, upload/download APIs |
| `web/updater.js` | Version, update checks and application dialog. `updateDialog`, `updateVersionText`. | `core.js`, updater and status APIs |
| `web/videoplay.js` | Source/player controls, clip boundaries and preview display. `vplayInit`, `vplayBuild`, `vplayUpdate`. | `core.js`, `app.js`, job source, transcript and clip APIs |
| `web/videoset.js` | Video-level overrides and pipeline redo UI. `vsetInit`, `redoStep`. | `core.js`, `app.js`, job override/redo endpoints |
| `web/webcampick.js` | Choose and commit a webcam crop rectangle. `webcamPicker`, `webcamChosen`. | `core.js`, job frame/webcam endpoints |
| `web/style.css`, `web/theme.css` | Base view styles and application theme rules. | `index.html` plus markup created by all feature scripts |

### Tests and benchmark entrypoints

- `tests/test_core.py` — Core regressions across highlights, transcripts, learning, community server, rendering and speaker helpers, scheduling, watcher rules, updates, chat, localization and JS contracts. `tests/test_video_detection.py` checks scene states, OCR, sampling and ranking on synthetic cases. `tests/test_full_upload_plan.py` covers gameplay selection, review gates, upload session recovery, quotas, and watcher races using fakes.
- `tests/conftest.py` redirects learning state to a temporary directory. `tests/smoke_render.py` runs synthetic media render checks. `tests/pip_check.py` wraps dependency checks with allowances for intentionally skipped optional dependencies.
- `benchmarks/bench.py` and `benchmarks/explore.py` — Evaluate highlight selection against replay curves and run held-out feature learning. They use `cases.json` and `heat/*.json` plus local cached media/job data or fetching.
- `benchmarks/boundaries.py [variants] [clips-per-video]`, `boundaries_pair.py <new> [old] [clips-per-video]`, `starts_fair.py <new> [old] [clips-per-video] [words]`, `show_edges.py [job-suffix] [count]`, and `show_pairs.py <new> [count]` — Analyze, compare, or print transcript-boundary variants or judge outputs. Filenames in this bullet are under `benchmarks/`.
- `benchmarks/arabic_wer.py [--prep | model-names...]`, `arabic_real_video.py`, and `timing_check.py` — Evaluate Arabic model accuracy, whole-video transcription and repaired word timing.
- `benchmarks/speaker_check.py <job> <clip> [output]`, `speaker_debug.py <job> <clip>`, `speaker_sync.py <job> <clip>`, `asd_scores.py <job> <clip> <start> <end>`, `av_sync.py <job> <clip>`, and `shot_steadiness.py <job> [clip-ids...]` — Inspect active-speaker and AV timing signals, visual evidence and shot stability.
- `benchmarks/chat_seek.py <video-id>`, `chat_vs_clips.py`, and `moment_spread.py <job> [chat]` — Probe replay fetching, compare chat scores with clipped moments and inspect time distribution of top candidates.
- `benchmarks/goal_demo.py`, `llm_judge.py [sample-count]`, `outline_demo.py <job-suffix> [lang] [redo]`, and `i18n_check.py [locale-files...]` — Exercise goal matching, LLM rating, outline retrieval and locale contracts.
- `benchmarks/README.md`, `docs/INSTALL.md`, `docs/USAGE.md`, `docs/PLATFORMS.md`, and `deploy/DEPLOY.md` — Record benchmark methodology, install and usage flows, publishing rules, and community deployment.

## 7. Configuration & Environment

### Environment names

A normal local run can use built-in defaults. Compose requires `DOMAIN` and `COMMUNITY_ADMIN`. A directly run community server needs `COMMUNITY_ADMIN` to enable authenticated training through the admin endpoint.

| Scope | Variable names and purpose |
| --- | --- |
| App, launcher and caches | `CLIPSURGE_DATA` for runtime root, `CLIPSURGE_PORT` for listener/relaunch, `CLIPSURGE_LLM` and `CLIPSURGE_WHISPER` for config defaults, `CLIPSURGE_LEARN_DIR`, `CLIPSURGE_SOUND_DIR`, `CLIPSURGE_EMBED_DIR` for specialized stores, `CLIPSURGE_NO_ASD` to suppress audiovisual active-speaker inference, `CS_DEBUG` for crop diagnostics. |
| MCP | `CLIPSURGE_URL` for destination service, and `PYTHONPATH` in examples generated by settings. |
| Installers | `CLIPSURGE_DIR`, `CLIPSURGE_CPU`, `CLIPSURGE_NOLAUNCH`, `CLIPSURGE_BRANCH` (shell installer), `CLIPSURGE_NOSHORTCUT` (Windows installer). Windows tooling also uses `LOCALAPPDATA`, `APPDATA`, `TEMP`, and `OS`; the shell installer uses `XDG_DATA_HOME` and `HOME`. |
| Native tools and isolated startup | `PATH`, `WINDIR`, `HF_HOME`, `HF_HUB_CACHE`, `XDG_CACHE_HOME`, `MPLCONFIGDIR`, `TEMP`, `TMP`. |
| Tests | `CLIPSURGE_SLOW` enables an optional finished-job regression. Test setup also uses `CLIPSURGE_LEARN_DIR`, `CLIPSURGE_DATA`, `COMMUNITY_DATA`, and `COMMUNITY_ADMIN`. |
| Community/Compose | `DOMAIN`, `COMMUNITY_ADMIN`, `COMMUNITY_DATA`, `HOST`, `PORT`, `CLIPSURGE_DATA`, `CLIPSURGE_LEARN_DIR`, `PYTHONPATH`. |

Provider settings, OBS credentials, optional search and stock media credentials, and platform OAuth client/token material are file- or UI-configured. Desktop YouTube credentials live in a local secrets area that depends on the data-root selection, and TikTok reuses the local secret-store location. Gameplay OAuth lives under `GameplayAutomation/youtube-secrets/`; its settings live in the ignored `GameplayAutomation/config.json`. The community signing key and update signing key are generated and stored locally.

### Local install, run and test

From the repo root, use Python 3.11 (the CI baseline) and install FFmpeg/FFprobe with libass support. On macOS the docs and CI use `ffmpeg-full`. On Linux, install system fonts suitable for captions. To use the current checkout, create and activate a venv or invoke its interpreter directly.

```text
python -m venv .venv
# Windows PowerShell activation: .\.venv\Scripts\Activate.ps1
# macOS/Linux activation: source .venv/bin/activate
python -m pip install -r dependencies/requirements.txt -c dependencies/constraints.txt
python -m pip install -r dependencies/requirements-ocr.txt -c dependencies/constraints.txt --no-deps
python -m pip install -r dependencies/requirements-lips.txt -c dependencies/constraints.txt --no-deps
python -m clipsurge.server
```

OCR and lip landmarks are optional. Their `--no-deps` installations use the existing headless OpenCV wheel. For supported NVIDIA setups, the installer can add dependencies from `dependencies/requirements-gpu.txt`. The server serves the frontend directly from its source files. Standard launchers run the venv interpreter, and `Start-Isolated.ps1` uses a separate port and checkout-local data/caches. Use the address printed by Uvicorn, then create a project. For gameplay setup, copy the example JSON to the local config and use `--local-only` for a local run. The optional community service can start with `python -m community_server.app` or with `docker compose --env-file deploy/.env -f deploy/docker-compose.yml up -d --build` after setting the named deployment variables.

```text
python -m pip install pytest
python -m pytest tests -q -p no:cacheprovider
python tests/pip_check.py
python tests/smoke_render.py
```

CI additionally starts the web server with a temporary data root and checks `/api/status`, `/api/setup/plan`, and `/`. Benchmarks that reuse old job IDs, source data or a connected LLM require those inputs.

## 8. Current Pain Points / Technical Debt (If Visible)

- **Large modules and mixed responsibilities.** `clipsurge/server.py` registers routes and starts several background routines at import time. `extras.py` spans signal extraction, OBS, timeline export, search and scheduling. The nightly runner combines scan policy, persistent state, retry decisions, and orchestration in one large routine. In the assistant, `assist`, `agent`, `actions`, and `chatfacts` call each other across routing, presentation, and mutations.
- **File-backed versioning and concurrency.** Jobs, projects, schedules, transfers, and the gameplay ledger are separate stores with dictionary-shaped records and different locking/write behavior. Job writes use an atomic replacement and a process-local lock. Live progress and previews are in memory. On startup, queued/running desktop jobs become interrupted and can be resumed. The media-worker lock is rooted at checkout `data/` even if the app data-root variable points elsewhere.
- **Single media workload.** The desktop pipeline deliberately uses one worker and heavy gameplay work shares its checkout-level lock. Long media can hit download, decode, transcription, disk, and rendering limits. Visual-state scans occur for full-video analysis and OCR/model stages are conditional. Some cached signals use file metadata keys. Save-space mode cuts disk/network use for the initial download but adds segment retrieval/alignment and reduces picture-based signals.
- **Graceful skips can conceal failures.** Optional integrations and startup recovery use broad catch-and-continue patterns. A job can reach done with individual clips in error. Logs, per-clip status, and per-feature progress matter when diagnosing incomplete results.
- **Project compatibility.** The direct CLI and MCP `create_job` use the legacy Inbox default without accepting a project ID. New installs no longer create that project automatically. The project-aware MCP flow uses `create_project` and `add_videos`.
- **Frontend coupling.** Classic scripts share globals, depend on their order in `index.html`, and use HTML construction and inline event handlers. The suite checks duplicate declarations and syntax when Node is available. It also has contract-style checks for specific behaviors.
- **Packaging drift.** OCR and lip packages intentionally bypass dependency resolution to avoid installing overlapping OpenCV wheels. The workaround requires a custom dependency check. The community Dockerfile installs a reduced unpinned dependency set while the desktop install uses constraints. The install docs differ on Python 3.12 support. CI tests 3.11.
- **Gameplay portability and publish policy.** The entrypoint uses Windows locking and a drive-specific default input location. A few benchmarks also assume checkout-specific paths. The gameplay docs mention public upload behavior while the checked-in example uses private visibility. The effective local configuration controls publishing. Changes to the mixed ledger schema and upload checkpoints should be assessed against resume, idempotency and review behavior.
- **Evidence limits for detector quality.** The replay-curve benchmark samples a small set and replay peaks are an imperfect label. Game events can depend on OCR, HUD templates, and action heuristics. Source validation and review gates handle some uncertain detections.
