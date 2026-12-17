# Clipsurge gameplay workflow

This handoff is for anyone operating or editing the gameplay automation on this Windows PC. The installation is `E:\Clipsurge-Test`. Work within that installation and keep its YouTube connection separate from other apps.

## Where things live

| Path | Purpose |
|---|---|
| `E:\Gaming Videos\<Game>\` | Incoming recordings. The first folder under the input root identifies the game. |
| `E:\Clipsurge-Test\GameplayAutomation\` | Windows runner, presets, YouTube uploader, configuration, logs and outputs. |
| `E:\Clipsurge-Test\AutoHighlights\auto_highlights.py` | Shared montage exporter, Delta Force kill-feed detection, arrow wipe and whoosh. |
| `GameplayAutomation\previews\` | Manually prepared previews and final edits. |
| `GameplayAutomation\exports\` | Default nightly output. Most reels have a `source.json` showing the source and preset. |
| `GameplayAutomation\state\` | The nightly input ledger and a separate manual upload log. Preserve these to avoid duplicate uploads. |
| `GameplayAutomation\youtube-secrets\` | Desktop OAuth client and refresh token. Keep this folder local and private. |

## Run the workflow

The Windows task **Clipsurge Gameplay Highlights** is scheduled daily at **7 p.m. IST**. It launches `GameplayAutomation\Run-Nightly.ps1`, which uses the installed Python virtual environment and writes dated logs. The PC and scheduled Windows session need to be available. The task handles new recordings after a ten-minute settling period. It skips the Desktop and Transition effects folders and any exact file paths listed in `preview_only` in `config.json`.

- **Delta Force** uses the masterDARK attacker-side kill feed for kill-focused cuts.
- **Fortnite** looks for on-screen eliminations and falls back to motion and audio.
- **Genshin Impact** looks for damage, story and event cues, or combat.
- **World War Z and other game folders** use the general motion-and-audio montage. Review candidate frames before calling a scene a kill or an important event.

### Preview without uploading

From PowerShell, use a separate input folder containing only the recording or test set you want to scan. Add a game-named subfolder with the recording inside it. Use separate state so a preview run does not mark the production recording as processed.

```powershell
Set-Location 'E:\Clipsurge-Test\GameplayAutomation'
$previewRun = Join-Path (Get-Location) ('test\preview-' + (Get-Date -Format 'yyyyMMdd-HHmmss-fff'))
& '..\.venv\Scripts\python.exe' '.\run_gameplay.py' `
  --input 'E:\Gaming Review' --output (Join-Path $previewRun 'exports') `
  --state (Join-Path $previewRun 'state') --local-only
```

For a single source already present under `E:\Gaming Videos`, a custom edit can read it in place. Save the output in the previews folder. For a custom long-form countdown, choose moments against the original recordings, maintain the full 16:9 frame, and add the opening title and numbered chapters. The standalone Delta Force exporter also supports `--long-form` for an uncapped local montage of detected kills, but it still produces a vertical crop.

## Editing defaults

- Shorts use a **1080 × 1920** edge-to-edge crop. Keep gameplay and commentary in frame and in sync. Use the source resolution for widescreen unless a different export is requested.
- Use one transition policy per montage. If enabled, use a bright, double-ended **left-to-right arrow at every internal cut**. It takes **0.45 seconds**, fully covers the frame in the middle, and uses a matching soft whoosh under gameplay. Pick a bright palette at random for each wipe and avoid repeating the previous color. Apply this rule across games and Shorts. If disabled, use straight cuts throughout. Keep continuous clips as one shot.
- On custom compilations, normalize loudness per clip and keep audio and video on the same cut timeline. Verify aspect ratio, duration, audio presence, and representative frames at the cuts with FFmpeg or FFprobe.
- Keep original recordings and earlier previews available. Export revisions as separate files.

## Publish and troubleshoot

The nightly run uses `youtube_privacy` in `config.json` and the dedicated OAuth connection in `youtube_upload.py`. For a manual upload, identify the exact approved export and the intended visibility. Add a descriptive title, Gaming category, relevant tags, and a concise description. For a long-form countdown, include timestamped chapters and use a regular watch link. Include a Shorts link for a vertical Short. Record the returned video ID and visibility in the manual upload log.

- **Missing or expired YouTube authorization**. Use `Connect-YouTube.bat` and authorize the intended channel. Keep tokens and OAuth client contents out of chat, logs and version control.
- **`uploadLimitExceeded`**. Keep the file pending and wait 24 hours before retrying. Do not reupload a confirmed successful video.
- **`upload-needs-review` or unclear result**. Check YouTube Studio and the ledgers for the video before retrying.
- **Nothing processed**. Check the game's folder name, the file's last-write time, exclusions and the `state\upload-history.csv` report. The upload ledger is `state\processed.sqlite`.
- **7 p.m. job did not run**. Check the Windows task and the dated log in `GameplayAutomation\logs`. Use `Get-ScheduledTaskInfo -TaskName 'Clipsurge Gameplay Highlights'` to verify the last and next run.

Before changing scripts, read `README.md` alongside this file and verify the currently installed code. Use local-only validation before testing automatic posting. A request for a preview keeps the result local; a manual public upload requires the user's go-ahead.
