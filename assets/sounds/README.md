# ClipSurge Sounds Library

Drop royalty-free audio files into the matching subfolders. ClipSurge auto-discovers `.wav`, `.mp3`, and `.ogg` files at runtime — no code changes needed. If any subfolder is empty, that layer is skipped cleanly.

## Subfolders
- `bgm/comedy/` — Quirky/playful instrumental tracks for `coop_hindi` (Far Cry 5, A Way Out). Mixed at `-27 dB` with FFmpeg sidechain ducking under speech.
- `bgm/action/` — Energetic/dark instrumental tracks for `solo_silent` (Delta Force Warfare & solo FPS). Mixed at `-21 dB`.
- `sfx/impact/` — Deep thud / vine boom (peak crashes, fails, final kills).
- `sfx/comedy/` — Short funny cues (bonk, bruh, record scratch, fail horn — used sparingly).
- `sfx/ui/` — Crisp pop / click (for `solo_silent` callout pop-ups).
- `sfx/transitions/` — Soft whoosh / swoosh (0.15–0.3s scene jumps).

SFX are mixed at `-13 dB`, hard-capped at **2 SFX per Short**, and spaced at least **3.0s apart**.

## Where to Download Safe Tracks
- **YouTube Audio Library** (YouTube Studio → Audio Library) — filter by *No attribution required* for the simplest workflow.
- **Freesound.org** — filter strictly by **Creative Commons 0 (CC0)** for SFX and short impacts.

## File Format Recommendations
- Prefer **48 kHz stereo `.wav`** (PCM 16-bit) or high-bitrate `.mp3`/`.ogg`.
- Keep SFX trimmed tightly with no leading silence so timestamps land on the beat.

## Optional CC-BY Attribution (`bgm/credits.json`)
If a BGM track requires attribution, create `assets/sounds/bgm/credits.json` mapping the filename (or relative path under `bgm/`) to a single-line credit. ClipSurge appends it cleanly above the 3 footer hashtags in the YouTube description:

```json
{
  "comedy/quirky-chase.mp3": "Music: \"Quirky Chase\" by Artist Name (CC BY 4.0) — https://example.com"
}
```
