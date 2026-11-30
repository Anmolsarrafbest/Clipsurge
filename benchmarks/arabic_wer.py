# Copyright (c) 2026 unlimitedera. All Rights Reserved.
"""Arabic transcription comparison on 150 held-out Egyptian clips with human reference text
(oddadmix/lahgtna-v3-small, test split). Prints word error rate per model (lower is better).
    python benchmarks/arabic_wer.py --prep      (once: fetch the clips)    |    python benchmarks/arabic_wer.py [names...]"""
import json, re, sys, time, unicodedata, wave
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent; sys.path.insert(0, str(ROOT))
import clipsurge.config  # sets up the CUDA library path
D = ROOT / "data/arabic_bench"
MODELS = {  # name: repo
    "large-v3 (current)": "Systran/faster-whisper-large-v3", "large-v3-turbo": "deepdml/faster-whisper-large-v3-turbo-ct2",
    "large-v2": "Systran/faster-whisper-large-v2", "ft-v3 (ahmedhany)": "dev-ahmedhany/whisper-large-v3-arabic-ft-v3-ct2-int8",
    "dialectal-v2 (oddadmix)": "SohailElsek/whisper-large-v3-arabic-dialectal-v2-ct2", "turbo egyptian (Marwan101)": "Marwan101/whisper-large-v3-turbo-egyptian-arabic-ct2-int8",
}
def norm(t):
    t = unicodedata.normalize("NFKD", t); t = "".join(c for c in t if not unicodedata.category(c).startswith("M") and c != "\u0640")
    t = re.sub(r"[إأآٱ]", "ا", t).replace("ى", "ي").replace("ة", "ه").replace("ؤ", "و").replace("ئ", "ي")
    t = re.sub(r"[^\w\s]|_", " ", t); t = re.sub(r"[0-9٠-٩]+", " ", t); return t.split()
def wer(ref, hyp):
    r, h = norm(ref), norm(hyp)
    if not r: return None
    d = list(range(len(h) + 1))
    for i in range(1, len(r) + 1):
        p, d[0] = d[0], i
        for j in range(1, len(h) + 1):
            cur = d[j]; d[j] = min(d[j] + 1, d[j - 1] + 1, p + (r[i - 1] != h[j - 1])); p = cur
    return d[len(h)], len(r)
def dur(f):
    with wave.open(str(f)) as w: return w.getnframes() / w.getframerate()
def main():
    from faster_whisper import WhisperModel
    refs = [x for x in json.loads((D / "refs.json").read_text("utf-8")) if 2 < dur(D / x["file"]) < 30][:100]
    names = sys.argv[1:] or list(MODELS); out = {}
    for n in names:
        t0 = time.time(); m = WhisperModel(MODELS[n], device="cuda", compute_type="float16"); E = N = 0; hyps = []
        for x in refs:
            segs, _ = m.transcribe(str(D / x["file"]), language="ar", beam_size=5, condition_on_previous_text=False, vad_filter=False)
            h = " ".join(s.text for s in segs); e, c = wer(x["ref"], h); E += e; N += c; hyps.append(h)
        out[n] = {"wer": round(100 * E / N, 1), "sec": round(time.time() - t0), "sample": hyps[:2]}
        print(f"{n:<28} WER {out[n]['wer']:>5}%   {out[n]['sec']}s for {len(refs)} clips", flush=True); del m
    (D / "result.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), "utf-8")
if __name__ == "__main__": main()
