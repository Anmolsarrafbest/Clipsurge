# ClipSurge Transitions Library

Drop-in visual transition assets discovered automatically at runtime. If these folders are empty, ClipSurge falls back cleanly to crisp hard cuts.

**Banned:** rainbow color bars and 880 Hz transition beeps.

## Subfolders
- `motion_graphics/` — Alpha-channel overlay clips (`.mov` ProRes 4444 or `.webm` VP9 with alpha).
- `luma_mattes/` — Black-and-white luma matte transition clips (`.mp4` or `.mov`). White reveals the incoming shot; black keeps the outgoing shot.
- `presets/` — Optional `.json` definitions for FFmpeg `xfade`/whip/zoom transitions.

## Exact Specs
- **Resolution:** `1080×1920` (9:16 vertical, SAR 1:1)
- **Frame rate:** `60 fps` (exact)
- **Duration:** `0.25–0.50 s` (hard-capped at `0.50 s`, centered across the segment cut point)
- **Alpha overlays:** ProRes 4444 (`yuva444p10le`) `.mov` or VP9 (`yuva420p`) `.webm`
- **No audio track** (pair sound separately via `assets/sounds/sfx/transitions/`)
