# Nightly gameplay highlights

All gameplay exports use the project-root `exports/<Game>/Shorts/<YYYY-MM-DD>/` and
`exports/<Game>/Long Videos/<YYYY-MM-DD>/`. The date is the local generation
date. Older scratch output lives under `data/export-artifacts`, and analytics
CSV reports live under `reports`. Run `organize_exports.py` to file new legacy
exports while updating upload ledger references.

## Hinglish Shorts

The two Windows tasks, desktop uploader and priority uploads share one Short
per India calendar day. The co-op calendar reserves its dates ahead of the
nightly job. Long-form uploads keep their separate limits. Unknown upload
outcomes retain the reservation to avoid accidental repeats. Check the
channel before resolving any upload marked for review.

Use `exports/Queued Videos/Shorts calendar.html` for the live schedule.
Only reviewed co-op edits with a matching digest are eligible. Old numbered
files and historical experiment slots stay out of the automatic queue.
`python GameplayAutomation/tools/away_out_queue.py --prepare-only` checks
the channel and rebuilds the calendar without publishing.

Run `python GameplayAutomation/tools/audit_shorts.py --limit 10` to compare
legacy edits and available editorial scripts against channel uploads. The
audit folder holds private numbered story JSON, a queue snapshot if supplied,
and HTML and JSON results. Scores help select candidates for review. Missing
source mappings, prior uploads and explicit editorial holds exclude a clip.

### Co-op workflow

Configure `coop_voice_tracks` by game only when both mics have distinct
isolated audio streams. For example, `{"A Way Out":{"mic":1,"friend":2}}`
assumes stream zero is gameplay. With two streams containing a local mic and
a combined game/chat track, use reviewed dialogue timing instead. Never
declare mixed chat as an isolated player. The nightly worker stages
candidates in `state/coop-review` for scene safety, punchline, caption and
POV review. The local Faster Whisper Medium model supplies word timings.

Run commands from the project root. A co-op story JSON contains `file`,
`game`, `source`, `title`, `header`, `windows`, `captions`, `mutes`,
`impacts` and either `isolated` stream mapping or `reviewed_dialogue` set
to true. Give each window as [start, end, x, y, width] in seconds and
1920 by 1080 source pixels. For a joint POV add a sixth object
`{"stack":true}` to one 2–4 second window. Captions use [start, end,
speaker index, Roman Hindi line]. Supply mute and impact ranges in source
seconds. Verify safety and timing before setting `reviewed` to true.

```powershell
python GameplayAutomation/tools/coop_render.py story.json 01-Bhai.mp4
python GameplayAutomation/tools/away_out_queue.py --schedule-reviewed 01-Bhai.mp4 --story story.json
```

Review the local render between commands. The first command targets 18–28s
with a 32s cap. Chronological edits are the default. An explicit
`--cold-open` needs `cue`, `punchline` and `cue_focus` [x,y,width].
Keep 0.5–1.5 seconds before the trigger and 0.5–1 second after the payoff.
The renderer uses 1080 by 1920, 60 fps and a local instrumental bed when
present. Use only cleared audio at `state/coop_hindi.wav` and optionally
`state/solo_silent.wav`. The loudness targets are −27 and −21 LUFS before
speech ducking. Titles stay below 55 characters and the description ends
with the game tag, #HindiGaming and #Shorts.

## Historical analytics

The retention-v1 publishing experiment is retired. Existing data remains available.

Open `state/shorts-experiment.html` for the queue, retention curves, milestones,
daily traffic and recommendation. The JSON and CSV beside it provide the
underlying data. Daily traffic covers the publication date and next six
Pacific dates. A plateau requires 500 total views and two consecutive days
at or below 10% of an earlier feed peak. Checkpoint ages use the existing
Pacific midnight convention. The decision requires six matched pairs within
six hours of coverage, 20% higher median seven-day views and days 3–7 feed
views, and at least 90% of the other group's median watch minutes. The
recommendation is advisory. The existing opening test uses separate samples.

## Reviewed Delta Force Shorts

Run `python GameplayAutomation/delta/delta_picks.py RECORDING PLAN.json` from the project
root to render local 10–16 second edits under `exports/Delta-Force/Shorts/YYYY-MM-DD`.
These edits use distinct source ranges and put the first action cue within
one second. They stay outside the scheduled upload queue and the frozen trial.
The plan needs the recording's `fingerprint` from the ledger or `fp` from
`fights.json` and a `shorts` list. Each Short has a unique lowercase
hyphenated `name`, a `title`, and ordered `cuts`. Set `start`, `cue` and
`end` in recording seconds. The renderer
uses the first audio track and writes timing and opening metadata in `source.json`.

## Edited long videos

Set `upload_edited_highlights` to `true` to schedule edited landscape videos.
The scheduler validates 600–900 seconds before uploading. It never falls
back to sending the recording. Existing raw upload sessions are held.
Priority uploads accept only finished project exports with edit metadata.
Delta Force session edits target 11 minutes of distinct fights with context.
If a recording has too few fights, keep it locally. Other games continue
to produce Shorts without automatically publishing their recordings.

## Delta Force weekly highlights

With `delta_weekly_highlights` enabled, daily scans create Shorts and save
the detection results. The first run on or after `delta_weekly_close_day` in India time ranks
the completed week's fights and queues a 16:9 recap plus a linked teaser.
By default the weekly edit reads the original recordings. Capture dates in
filenames take precedence over last modified dates. Each run handles at
most one completed week, starting at `delta_weekly_start` (a boundary date in
YYYY-MM-DD format), or the previous week if omitted. Weeks with too little
strong footage are skipped. The planner adds distinct fights beyond the first
ten until it can make a 10–12 minute edit. All long uploads must pass the
10–15 minute duration check. Weekly-only mode also allows previously prepared
session edits with a recorded digest. The weekly setting takes precedence over pairs.

### Delta Force storage

Enable `delta_saved_footage` alongside weekly highlights and full uploads to
archive ranked fights with extra context, preserving original video and audio
tracks under `exports/Delta-Force/Saved Footage/<week start>/<session>/`.
The weekly editor reads these clips on their original timeline.

Live runs remove a recording only after its Shorts have rendered, its saved
clips have passed integrity checks, and the connected channel reports the
matching session edit as public and processed with the expected upload size.
The weekly recap and its rendered teaser have a separate check. Once the
recap passes the same publication checks, the scheduler removes the saved
fights for its sessions. Incomplete weeks retain their clips. A later run
rechecks pending publications. Local-only runs do not perform cleanup.

## Delta Force session pairs

With `delta_pair_highlights` enabled, the scanner considers two new, settled
Delta Force recordings in the same run. It needs at least two recording slots
and full video uploads enabled for live runs. The original per-recording preset
handles single recordings, sparse sessions and runs with the option disabled.

The pair editor ranks separate fights using the player feed, pace and optional
local HUD text. It produces a 10–12 minute 16:9 edit and one 10–16 second
vertical teaser. Only the two edits enter the upload queue. The teaser waits
for its parent ID, then includes the URL in its description. YouTube Studio
handles the separate clickable Related Video setting.

For an offline preview, use a separate state directory so the preview does
not mark the originals as processed in the nightly ledger.

```powershell
.venv\Scripts\python.exe GameplayAutomation\run_gameplay.py --local-only --state exports\pair-preview-state --output exports\pair-preview
```

Use a fresh preview state directory when repeating the same inputs.

## Set up a new checkout

Use the Clipsurge Python virtual environment and make sure FFmpeg and FFprobe are on PATH. Install the main requirements and the OCR requirements as documented at the repository root. In this folder, copy `config.example.json` to `config.json`. The example defaults to private uploads. On an existing installation, retain its local configuration.

OAuth credentials and tokens belong in the local `youtube-secrets` folder. The repository excludes that folder, local configuration, exports, previews, logs, and run state.

Put completed recordings in a game folder under E:\Gaming Videos. For example, use E:\Gaming Videos\Genshin Impact\match.mp4. Windows Task Scheduler runs Clipsurge Gameplay Highlights at 7 p.m. IST. The computer must be on and your Windows user must be signed in. Sleep wake-up also depends on Windows power settings.

The job processes new recordings at least ten minutes after their last write. It skips the Desktop and Transition effects folders and recordings listed in preview_only. Delta Force uses the masterDARK kill feed with the current HUD layout. The first folder under E:\Gaming Videos selects the preset. Fortnite checks the on-screen elimination message and uses motion and audio as a fallback. Other game folders use the general motion and audio detector. The general detector can pick a busy scene that is not a highlight. Exports are cropped to 1080 × 1920 and use game-specific duration limits.

Exports, logs and processed-file records are stored in this folder. Review the reel and review.csv under exports. A scan can refresh Analytics for existing Shorts even when there are no new recordings.

The nightly task opens a live log window and runs the uploader in a separate background process. You can close the log window while a run is active. The worker keeps writing to the dated log and its own log under `logs/runs`.

The scheduler stores upload state in `state/processed.sqlite` using SQLite WAL mode. On first use, it imports the old `state/processed.json` in one transaction and leaves that file as a backup. The database is the source of truth after migration. Use `state/upload-history.csv` to review uploads. The CSV is an export and editing it does not change the queue. For SQL queries, use `upload_records` for recording and Short rows and `daily_upload_counts` for daily counters. Keep the database private because it can contain resumable upload links.

## Connect YouTube

1. In a dedicated Google Cloud project, enable YouTube Data API v3 and create an OAuth client of type Desktop app.
2. Put the downloaded client JSON in youtube-secrets\desktop-client.json. Keep it and token.json private.
3. Run Connect-YouTube.bat and authorize the YouTube channel that should receive the videos.
4. New reels generated by the nightly job upload to YouTube with public visibility. To change the visibility for future uploads, set youtube_privacy in config.json to private, unlisted or public.

Reels queued before authorization can publish after you connect YouTube. A run with
`--local-only` keeps newly processed recordings and their reels outside the automatic
upload queue. `preview_only` and `never_upload` exclusions persist by recording fingerprint
once observed. The default publishing limits are one full video and one Short per day.
Set `max_full_uploads_per_day` and `max_shorts_per_day` to choose other limits.

Ordinary DNS failures retry on a later run. When YouTube has issued a resumable
upload URL, the scheduler keeps the URL in local state and checks progress before
resending bytes. An ambiguous upload without a recoverable session is held.
Check YouTube Studio before submitting it again.

The scheduler uploads eligible Shorts before starting long-form uploads. Edited highlights have a separate default limit of one per day. The scheduler includes the full video URL if it already exists, or adds it to the Short's description later. It logs the Studio edit link for setting the Shorts player's Related video field.

Long-form gameplay uploads declare **Not Made for Kids**. Delta Force and Genshin Impact long-form videos go to the **Delta Force** and **Genshin Impact** playlists respectively. The uploader reuses an existing playlist with the matching name or creates it if needed. YouTube Studio controls the uploader's separate 18+ restriction setting.

When Genshin footage shows domain UI text, the exporter uses one of four domain-farming titles. Tags go in YouTube's tags field. An optional `genshin_upcoming_materials` object in `config.json` maps upcoming character names to lists of confirmed material names. A character is tagged on domain footage when the character name or a listed material appears on screen. The release-note roster supplies other character names when they appear in the clip.

## YouTube Analytics and Spiral Abyss openings

Enable **YouTube Analytics API** in the same Google Cloud project as YouTube Data API v3, then run `Connect-YouTube.bat` again and grant the read-only scopes. The publishing workflow can continue while Analytics authorization is pending.

The nightly run reads per-Short analytics and writes `state/analytics-insights.json`. To refresh the report without scanning recordings or publishing, run this from the repository root.

```powershell
.\.venv\Scripts\python.exe .\GameplayAutomation\analytics\analytics_feedback.py
```

The Head Shorts Editor LLM system prompt and strict JSON validator live in
`GameplayAutomation/tools/head_shorts_editor.py` (opt-in for co-op staging via
`"head_shorts_editor_llm": true` in `config.json`, or standalone with
`--dry-run` / `--transcript`). Invalid or unconfigured LLM responses fail
closed and never mark candidates as reviewed.

The 24-hour, 48-hour, and 7-day checkpoints use the closest Pacific calendar-day cutoff. The report records the actual hours covered, and comparisons match clips within six hours of coverage and with similar lengths. YouTube data can take up to several days to appear. Older public Shorts can use their publication timestamp as a fallback. The engagement share is calculated from API views and engaged views. Studio reports its own swipe rate.

Eligible Spiral Abyss Shorts alternate between the standard opening and a one-second lead-in to a verified hit. Both cuts keep the same duration and stay within the same menu-free span. The report recommends a style after at least four matched pairs at the 48-hour or 7-day checkpoint. Each Short needs at least 50 views, and one of the two median metrics must improve by at least 10% relative without a conflicting winner. The default is recommendation-only. Set `auto_apply_analytics` to `true` to apply a current recommendation to future eligible cuts.

## Automatic game presets

Use Delta Force Warfare recordings only. The 16:9 feed detector groups
confirmed kills. Silent Shorts use a center crop, enlarged kill feed and
Hinglish headline. Other solo games use motion, OCR and visual events.
The target is 10–16 seconds with an 18-second maximum. Genshin single-hit
claims still require verified damage above 400,000.

## Transitions and long-form exports

A montage uses a bright left-to-right arrow at every cut or straight cuts throughout. The double-ended arrow covers the whole frame as it crosses in 0.45 seconds. Each wipe gets a random bright palette that differs from the previous wipe. A short whoosh plays with the arrow when the source has audio. This rule applies to transition-enabled Shorts across all games. Continuous presets keep their source shot intact.

The standalone Delta Force exporter uses the same transition logic for a longer montage. From the Clipsurge installation folder, run:

```powershell
.\.venv\Scripts\python.exe .\AutoHighlights\auto_highlights.py "E:\Gaming Videos\Delta Force\match.mp4" --long-form
```

The long-form option keeps all non-overlapping detected highlights and saves the result locally.


## Detection review

Each new export records its selection reason in `source.json`. Genshin completion
banners and damage detected on adjacent frames qualify for automatic publishing.
Motion-only picks, dialogue and unverified damage are saved as
`highlight-needs-review`. To queue a reviewed export for a later scheduled run,
pass `--approve-reel` with the MP4 path. Explicit upload exclusions still apply.
Additional Delta Force HUD templates can be placed in AutoHighlights as
`kill-feed-*.png`.
Fortnite gives Victory Royale and elimination banners priority. World War Z
checks for a mission result at a small number of timestamps. If local OCR is
unavailable, these presets can still save motion-based exports for review.

The nightly run tries eligible queued uploads before processing new recordings. Set `max_recordings_per_run` in `config.json` to change the default of two new recordings per run. Use zero to process the entire backlog. Each recording is processed in sequence.

## Automatic recovery

For Shorts that were already published, the scheduler saves the link work when it records the full video ID. It checks up to ten outstanding description links per run, oldest attempt first. A timeout or unavailable Short stays pending for a later run. An existing URL is accepted. If adding the URL would cut off existing text, the history shows `review` so you can edit the description in Studio. YouTube's Related video setting is separate.

New recordings have priority over due retries. An unsuccessful analysis or render is eligible again the next local calendar day, then three days after the second failure. The third failure puts that version in `processing-needs-review`. See `state/upload-history.csv` for errors, attempt counts, retry dates and link status. A size or modification-time change resets the processing hold. To release the hold manually, run the following command from the repository root with the recording's actual path. It only clears the hold for a future scan.

```powershell
.\.venv\Scripts\python.exe GameplayAutomation\run_gameplay.py --retry-recording "E:\Gaming Videos\Game\match.mp4"
```

During FFmpeg scans and encoding, the watchdog monitors decoded data or advancing frame and media-time counters. The default inactivity limit is 300 seconds. To change it, set the positive integer environment variable `CLIPSURGE_FFMPEG_IDLE_SECONDS` for the process running ClipSurge. A stalled recording follows the processing retry schedule. Probes and individual thumbnail reads have separate short deadlines. Low disk space and a busy shared worker pause processing without charging the recording a failure.

### GPU memory and fallback

Auto and NVENC request CUDA video decoding and H.264 NVENC for supported
FFmpeg jobs. Windows OpenCV seeks request D3D11. Selecting CPU (x264)
disables these requests. Audio, OCR, many filters and stream copies remain
outside NVENC.

GPU work starts with at least 2,304 MiB free on NVIDIA device 0. During
FFmpeg work, free VRAM is checked about every two seconds. Below 1,536 MiB
the affected stage restarts on CPU. OpenCV switches at the next seek.
Hardware FFmpeg errors also trigger one software retry. Missing memory
telemetry selects CPU. These thresholds provide headroom for a second
application, without reserving VRAM or enforcing a hard allocation limit.
