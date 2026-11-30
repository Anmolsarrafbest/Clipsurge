# Clipsurge benchmarks and tests

Run from `F:\Cliptastic`:

| What | Command | Time |
|---|---|---|
| Regression tests | `.venv\Scripts\python.exe -m pytest tests -q` | 10 s |
| Detection benchmark | `.venv\Scripts\python.exe benchmarks\bench.py` | 5 to 20 min |
| Which signals predict replays | `.venv\Scripts\python.exe benchmarks\bench.py --signals` | 5 min |
| Can a model learn it (held-out) | `.venv\Scripts\python.exe benchmarks\explore.py` | 10 min |
| Arabic word error rate | `.venv\Scripts\python.exe benchmarks\arabic_wer.py` | 30+ min, downloads about 12 GB |
| Do clips start and end cleanly | `.venv\Scripts\python.exe benchmarksench.py --edges` | 3 min |
| Goal matching on your videos | `.venv\Scripts\python.exe benchmarks\goal_demo.py` | 1 min |

Set `CLIPSURGE_SLOW=1` to include the detection guard inside pytest.

## How detection is measured
YouTube's "most replayed" curve is used as an outside measure of which moments people go back to.
It comes from your own finished jobs (7 videos: gaming, a talk, an interview, Egyptian Arabic).
Weaknesses: it is a noisy proxy, only 100 points per video, it favours the opening minutes, and 7 videos is a small set.
The numbers below should move you to test further, not to trust any single figure.

## Results (2026-11-30)
**Top-10 picks, replay percentile (0.50 = chance):** random 0.51, loudest-only 0.55, old scoring 0.49, meaning-only 0.55.
Meaning-only vs old scoring: +0.06 ± 0.04 per video, better on 5 of 7. Not statistically solid.

**Each signal alone, over every candidate moment, with the opening-minutes bias removed:**
every signal is within about ±0.05 of zero (loudness peak 0.00, keywords +0.02, meaning score +0.02).
Talking speed is slightly negative (-0.11 ± 0.05).

**A model trained to predict replays, tested on a video it never saw:**
the 8 numbers reach +0.04. The meaning vectors reach -0.10 (worse than chance).

**The connected AI model as judge** (Huihui-Qwythos 9B, about 1,100 random moments across the 7 videos, same measure):
AI ratings -0.04 ± 0.06, old scoring -0.05 ± 0.06, loudness -0.02 ± 0.05. The AI judge does not predict replay peaks either.
Run it with `benchmarks\llm_judge.py 200` (needs a model running in Clipsurge, about 4 minutes).

**What this means:** none of the current signals has been shown to predict replays, and the meaning score is no exception.
The meaning "interest" blend is therefore OFF by default (`features.sem_weight = 0`). Goal matching in any language is ON, because
it does something old word matching cannot (an English goal now finds moments in Arabic video). It is tested by examples, not by this benchmark.

## Arabic transcription (150 held-out Egyptian clips with human text, 87 used; lower is better)
| Model | Word errors |
|---|---|
| arabic-dialects (oddadmix v2, third-party copy) | 11.7% |
| large-v3 (current Auto) | 16.8% |
| large-v3-turbo | 18.5% |
| ft-v3 (dev-ahmedhany) | 20.3% |
| large-v2 | 20.8% |
| turbo egyptian (Marwan101) | 24.1% |

The clips come from the same collection oddadmix trained on (a different split), so its lead is probably larger here than on your own videos.
On a 2.5 minute piece of your real video it read some parts more cleanly than large-v3 (large-v3 printed stray words such as "moeten"),
but it returned longer blocks and the last part differed from large-v3 (I cannot say which is right without a reference).
Word timing: one run showed 60 of 388 words with zero length, a rerun on the same audio showed 2 of 377. Results on the GPU are not repeatable,
so do not read one run as a fixed trait. Clipsurge now repairs a phrase's word timing only when that phrase looks broken.
Offered as an optional model, not the default.

## Clip start and end points
Strict check (a sentence end or a real pause, filler words not allowed at the start), 7 videos, 10 clips each:
clean starts 69% -> 91%, clean ends 66% -> 93% after tidying. The Arabic video has no punctuation or pauses in its word times,
so its row is not reliable. Tidying moves a start up to 3 s and an end up to 4 s and keeps the clip length in range. On by default (`features.snap_sentences`).

## Sound events and picture motion (new signals)
Laughter, cheering, shouting and bangs come from YAMNet (Apache-2.0, 16 MB, 2 s for 21 minutes of audio). Motion reads the picture at 64x36
(about 3 minutes per hour of video, so it is off by default).
Alone, over every candidate: sound events +0.10 ± 0.08 and motion +0.07 ± 0.05 (local measure), positive in 6 of 7 videos each.
As pick rules on the top-10 measure they did not help: 0.52 to 0.53 against 0.49 for today's scoring and 0.51 for chance.
So both stay at weight 0. They are recorded as numbers for each clip, so your own learning can use them.

## Honest summary
Nothing tested so far predicts replay peaks well enough to change the default picks. The clean start/end work is the one
change with a clear measured gain. The next real gains need your own labels (Quick review, thumbs, views of posted clips).
