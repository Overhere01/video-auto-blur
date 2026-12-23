"""Measure the tool on the sample clip, against the labels written when the clip was made."""

import hashlib
import json
import subprocess
import tempfile
import time
from collections import defaultdict
from pathlib import Path

import numpy as np

from auto_blur import blur_video, detect_all, link, plan_masks, probe, read_frames

HERE = Path(__file__).parent
SAMPLE = HERE.parent / "assets/sample.mp4"


def covered(label, boxes):
    """True when the masks hide at least 90% of the labelled box."""
    x0, y0, x1, y1 = (round(v) for v in label)
    hidden = np.zeros((max(1, y1 - y0), max(1, x1 - x0)), bool)
    for a, b, c, d in boxes:
        hidden[max(0, int(b) - y0):max(0, int(d) - y0), max(0, int(a) - x0):max(0, int(c) - x0)] = True
    return hidden.mean() >= 0.9


def score(masks, labels):
    hits, gaps, subjects = defaultdict(list), 0, defaultdict(list)
    for n, who, cls, *box in labels:
        ok = covered(box, masks[n])
        hits[cls].append(ok)
        subjects[who].append((n, ok))
    for seen in subjects.values():
        good = [n for n, ok in seen if ok]
        gaps += sum(not ok and bool(good) and good[0] < n < good[-1] for n, ok in seen)
    return {**{c: sum(v) / len(v) for c, v in hits.items()}, "gap": gaps / len(labels)}


def fingerprint(path, *args):
    return subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), *args, "-f", "md5", "-"],
                          capture_output=True, check=True).stdout


def main():
    labels = json.loads((HERE / "labels.json").read_text())
    before = hashlib.sha256(SAMPLE.read_bytes()).hexdigest()
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "out.mp4"
        start = time.perf_counter()
        report = blur_video(SAMPLE, out, say=lambda _: None)
        fps = report["total_frames"] / (time.perf_counter() - start)
        audio = ["-map", "0:a", "-c", "copy"]
        same_audio = fingerprint(SAMPLE, *audio) == fingerprint(out, *audio)
    same_source = hashlib.sha256(SAMPLE.read_bytes()).hexdigest() == before

    info = probe(str(SAMPLE))
    found = detect_all(read_frames(str(SAMPLE), info))
    each_alone = [{"class": c, "hits": [(n, p, box)]} for n, f in enumerate(found) for c, p, *box in f]
    linked = link(found, round(info["fps"]))
    print(f"{len(labels)} labelled faces and plates in {len(found)} frames\n")
    print("| Setup | Faces covered | Plates covered | Gaps |\n| --- | --- | --- | --- |")
    for name, tracks, hold, padding in (
        ("Each frame on its own", each_alone, 0, 0),
        ("+ 15% padding", each_alone, 0, 0.15),
        ("+ filling gaps between sightings", linked, 0, 0.15),
        ("+ 5 frames before and after (default)", linked, 5, 0.15),
    ):
        s = score(plan_masks(tracks, len(found), hold, padding)[0], labels)
        print(f"| {name} | {s['face']:.1%} | {s['plate']:.1%} | {s['gap']:.2%} |")
    print(f"\nSpeed, start to finish: {fps:.0f} frames a second at {info['width']}x{info['height']}")
    print(f"Original file unchanged: {same_source}. Audio identical: {same_audio}.")


if __name__ == "__main__":
    main()
