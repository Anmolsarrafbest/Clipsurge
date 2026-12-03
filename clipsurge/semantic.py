# Copyright (c) 2026 unlimitedera. All Rights Reserved.
"""Meaning-based scoring. A small multilingual embedding model (multilingual-e5-small, ONNX, runs on the CPU,
about 120 MB) turns text into vectors, so an Arabic joke and an English joke land in the same place.
Used for: how interesting a moment sounds, and how well it matches the creator's goals, in any language."""
import hashlib, os, threading
from pathlib import Path
import numpy as np
from .config import DATA

REPO, ONNX = "Xenova/multilingual-e5-small", "onnx/model_quantized.onnx"
DIR = Path(os.environ.get("CLIPSURGE_EMBED_DIR") or (DATA / "models" / "embed")); _lock = threading.Lock()
_S = {}; _cache = {}

POS = [
    "A shocking surprise that nobody expected", "A hilarious joke and everyone laughing out loud",
    "An emotional personal story about a hard moment in life", "A bold, controversial opinion",
    "A heated argument between two people", "A powerful lesson that changes how you think",
    "An unbelievable reaction to something crazy that just happened", "Revealing a secret or a surprising fact",
    "A funny punchline after a build up", "An intense, dramatic, high stakes moment",
    "مفاجأة صادمة محدش كان متوقعها", "نكتة مضحكة والكل بيضحك", "قصة مؤثرة عن موقف صعب في الحياة",
    "رأي جريء ومثير للجدل", "خناقة وجدال حاد بين اتنين", "درس مهم بيغير طريقة تفكيرك", "رد فعل مش معقول على حاجة مجنونة حصلت",
]
NEG = [
    "Hello everyone, welcome back to the channel, don't forget to like and subscribe", "This video is sponsored by",
    "Let me read the chat and say hi to everyone", "Um, so, let me just check something, one second",
    "Thanks for watching, see you next time, bye", "Small talk about nothing important",
    "اهلا بيكم في قناتنا لا تنسوا الاشتراك واللايك", "ثواني بس اشوف الشات", "شكرا على المشاهدة نشوفكم في الفيديو القادم",
]

def available():
    return (DIR / "model.onnx").exists() and (DIR / "tokenizer.json").exists()

def download(log=print):
    from huggingface_hub import hf_hub_download
    DIR.mkdir(parents=True, exist_ok=True)
    log("Downloading the meaning model (about 120 MB)")
    p = hf_hub_download(REPO, ONNX); q = hf_hub_download(REPO, "tokenizer.json")
    import shutil; shutil.copy(p, DIR / "model.onnx"); shutil.copy(q, DIR / "tokenizer.json")

def _load():
    with _lock:
        if _S: return _S
        if not available(): download()
        import onnxruntime as ort
        from tokenizers import Tokenizer
        tk = Tokenizer.from_file(str(DIR / "tokenizer.json")); tk.enable_truncation(256); tk.enable_padding()
        so = ort.SessionOptions(); so.intra_op_num_threads = max(2, (os.cpu_count() or 4) // 2)
        _S.update(tk=tk, sess=ort.InferenceSession(str(DIR / "model.onnx"), so, providers=["CPUExecutionProvider"]))
        _S["names"] = {i.name for i in _S["sess"].get_inputs()}
        return _S

def embed(texts, kind="passage", batch=32):
    """L2-normalised vectors, one row per text."""
    s = _load(); out = [None] * len(texts); todo = []
    for i, t in enumerate(texts):
        k = hashlib.md5((kind + "|" + t).encode("utf-8")).hexdigest()
        if k in _cache: out[i] = _cache[k]
        else: todo.append((i, k, f"{kind}: {t.strip()[:1500] or ' '}"))
    for b in range(0, len(todo), batch):
        chunk = todo[b:b + batch]; enc = s["tk"].encode_batch([c[2] for c in chunk])
        feed = {"input_ids": np.array([e.ids for e in enc], dtype=np.int64), "attention_mask": np.array([e.attention_mask for e in enc], dtype=np.int64)}
        if "token_type_ids" in s["names"]: feed["token_type_ids"] = np.zeros_like(feed["input_ids"])
        h = s["sess"].run(None, feed)[0]; m = feed["attention_mask"][..., None].astype(np.float32)
        v = (h * m).sum(1) / np.clip(m.sum(1), 1, None); v /= np.linalg.norm(v, axis=1, keepdims=True) + 1e-9
        v = np.round(v, 3); v /= np.linalg.norm(v, axis=1, keepdims=True) + 1e-9      # rounded: the same text always gives the same numbers, whatever it was batched with
        for (i, k, _), vec in zip(chunk, v): _cache[k] = out[i] = vec.astype(np.float32)
    if len(_cache) > max(20000, 3 * len(texts)): _cache.clear()      # never so small that the next call starts over
    return np.vstack(out) if out else np.zeros((0, 384), np.float32)

def interest(texts):
    """How much each text sounds like a moment worth clipping (higher is better). Raw number, compare within one video."""
    E = embed(texts); P = embed(POS, "query"); N = embed(NEG, "query")
    sp = np.sort(E @ P.T, axis=1)[:, -2:].mean(axis=1); sn = (E @ N.T).max(axis=1)
    return sp - 0.6 * sn

def goal_match(texts, goals):
    """Similarity of each text to the closest goal, as a 0..1 strength (0 = no real match). goals: list of strings."""
    goals = [g for g in goals if g and g.strip()]
    if not goals or not texts: return np.zeros(len(texts))
    sim = (embed(texts) @ embed(goals, "query").T).max(axis=1)
    z = (sim - sim.mean()) / (sim.std() + 1e-6)
    return np.clip((z - 0.3) / 1.7, 0, 1)
