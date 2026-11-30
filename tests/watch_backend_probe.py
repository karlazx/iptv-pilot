"""Compare unprompted and prompted watch recognition on synthetic speech."""

import argparse
import hashlib
import json
import os
import subprocess
import time
from pathlib import Path

from iptv_pilot.asr.inference import get_session
from iptv_pilot.watch.asr import infer
from iptv_pilot.watch.matching import hits
from scripts.diagnostics.evaluate_asr import edit_distance, normalize

SAMPLES = [
    ("en", "Mira Solano discussed the weather near Mount Roraima.", "Mira Solano", [], True),
    ("en", "The report mentions I B M in the technology section.", "International Business Machines", ["IBM", "I B M"], True),
    ("en", "Travelers arrived in Inverness after sunset.", "Inverness", [], True),
    ("en", "Travelers arrived in Manchester after sunset.", "Inverness", [], False),
    ("zh", "新闻提到了青岛和海南。", "青岛", [], True),
    ("zh", "这次报道介绍了清华大学。", "清华大学", ["清华"], True),
    ("zh", "这一期节目讲了北京的天气。", "青岛", [], False),
    ("zh", "这里有一条关于内蒙古的新闻。", "内蒙古", [], True),
]


def generate(folder):
    folder.mkdir(parents=True, exist_ok=True)
    for index, (language, text, *_rest) in enumerate(SAMPLES):
        subprocess.run(["espeak-ng", "-v", "en-us" if language == "en" else "cmn", "-s", "150",
                        "-w", str(folder / f"{index}.wav"), text], check=True, timeout=15)


def measure(folder, expected):
    model = os.getenv("ASR_MODEL", "small")
    started = time.monotonic()
    session = get_session(model)
    infer(folder / "0.wav", "en")
    warmup = time.monotonic() - started
    runtime = session.metadata()
    if runtime["engine"] != expected:
        raise RuntimeError(f"Expected {expected}, got {runtime}")
    prompt_supported = session.supports_prompt()
    files = [folder / f"{index}.wav" for index in range(len(SAMPLES))]
    corpus = hashlib.sha256(b"".join(path.read_bytes() for path in files)).hexdigest()
    variants = [False, True] if prompt_supported else [False]
    for prompted in variants:
        results = []
        for path, (language, text, canonical, aliases, expected_hit) in zip(files, SAMPLES, strict=True):
            started = time.monotonic()
            rows, actual = infer(path, language, prompt=", ".join([canonical, *aliases]) if prompted else None)
            if actual["engine"] != expected:
                raise RuntimeError(f"Backend fell back during inference: {actual}")
            elapsed = time.monotonic() - started
            rule = {"keywords": [], "term_ids": ["term"], "channel_id": "synthetic", "exclude": []}
            terms = {"term": {"name": canonical, "aliases": aliases}}
            detected = bool(list(hits(rule, terms, [], rows)))
            hypothesis = "".join(row["text"] for row in rows)
            results.append({"expected": expected_hit, "hit": detected, "seconds": elapsed,
                            "errors": edit_distance(normalize(text), normalize(hypothesis)),
                            "characters": len(normalize(text))})
        print(json.dumps({
            "backend": runtime["engine"], "device": runtime["device"], "model": model, "prompted": prompted,
            "prompt_supported": prompt_supported, "samples": len(results), "corpus_sha256": corpus,
            "false_positives": sum(not row["expected"] and row["hit"] for row in results),
            "misses": sum(row["expected"] and not row["hit"] for row in results),
            "character_error_rate": round(sum(row["errors"] for row in results) / sum(row["characters"] for row in results), 4),
            "inference_seconds": round(sum(row["seconds"] for row in results), 2),
            "warmup_seconds": round(warmup, 2),
        }), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["generate", "faster_whisper", "openvino"])
    parser.add_argument("folder", type=Path)
    args = parser.parse_args()
    if args.mode == "generate":
        generate(args.folder)
    else:
        measure(args.folder, args.mode)
