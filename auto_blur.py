"""Blur faces and license plates in a video, entirely on this computer."""

import argparse
import json
import os
import subprocess
import sys
import tempfile
import threading
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction
from pathlib import Path

import cv2
import numpy as np
import onnxruntime as ort

MODELS = Path(__file__).parent / "models"
CLASSES = ("face", "plate")
STYLES = ("mosaic", "gaussian", "solid")
MIN_CONF = 0.25  # low on purpose: an extra blur is cheaper than a missed face
SURE_CONF = 0.45  # at or above this the tool is confident it found something
# Without these, ffmpeg's quick colour conversion tints the picture slightly green.
ACCURATE = "flags=bicubic+accurate_rnd+full_chroma_int"
MP4_AUDIO = {"aac", "mp3", "ac3", "eac3", "alac", "opus"}


# --- reading and writing video -------------------------------------------------------------------


def probe(path):
    """Everything needed to decode the video and write it back unchanged apart from the blur."""
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_streams", "-of", "json", path], capture_output=True, text=True
    )
    streams = json.loads(out.stdout or "{}").get("streams", [])
    videos = [s for s in streams if s["codec_type"] == "video" and not s["disposition"]["attached_pic"]]
    if out.returncode or not videos:
        raise ValueError(f"{path} is not a video ffmpeg can read. {out.stderr.strip()}")
    v = videos[0]
    w, h = v["width"], v["height"]
    sar = v.get("sample_aspect_ratio", "1:1").replace(":", "/")
    if any(d.get("rotation", 0) % 180 for d in v.get("side_data_list", [])):
        w, h = h, w  # ffmpeg turns phone video upright as it decodes
        sar = "/".join(reversed(sar.split("/")))
    nominal, average = (Fraction(v[k]) if v[k] != "0/0" else 0 for k in ("r_frame_rate", "avg_frame_rate"))
    # Variable-rate video reports a nominal rate far from its average. Use the average there.
    fps = nominal if not average or abs(nominal - average) <= average / 100 else average
    matrix = v.get("color_space")
    if matrix not in ("bt709", "smpte170m", "bt470bg", "bt2020nc"):
        matrix = "bt709" if h >= 720 else "smpte170m"
    return {
        "index": v["index"], "width": w, "height": h, "fps": fps, "matrix": matrix,
        "sar": sar if not sar.startswith("0") and not sar.endswith("/0") else "1/1",
        "trc": v.get("color_transfer"), "primaries": v.get("color_primaries"),
        "audio": [s.get("codec_name", "unknown") for s in streams if s["codec_type"] == "audio"],
    }


def read_frames(path, info, problems=None):
    """Yield every frame as a BGR array. Constant frame rate keeps the picture in step with the audio."""
    w, h = info["width"], info["height"]
    size = w * h * 3
    with tempfile.TemporaryFile() as log:
        proc = subprocess.Popen(
            ["ffmpeg", "-v", "error", "-nostdin", "-i", path, "-map", f"0:{info['index']}",
             "-vf", f"scale=in_color_matrix={info['matrix']}:{ACCURATE}", "-fps_mode", "cfr", "-r", str(info["fps"]),
             "-f", "rawvideo", "-pix_fmt", "bgr24", "-"],
            stdout=subprocess.PIPE, stderr=log, bufsize=size,
        )
        finished = False
        try:
            while len(data := proc.stdout.read(size)) == size:
                yield np.frombuffer(data, np.uint8).reshape(h, w, 3)
            finished = True
        finally:
            proc.stdout.close()
            if not finished:
                proc.kill()
            code = proc.wait()
        log.seek(0)
        text = log.read().decode(errors="replace").strip()
        if code:
            raise RuntimeError(f"ffmpeg could not decode {path}: {text}")
        if text and problems is not None:
            problems.append(text.splitlines()[0])


def open_writer(path, source, info, log):
    # iPhones add a second, spatial track that ffmpeg cannot read. Keep the tracks MP4 can hold as they are;
    # only when there are none, convert the first.
    ready = [i for i, a in enumerate(info["audio"]) if a in MP4_AUDIO]
    sound = [x for i in ready for x in ("-map", f"1:a:{i}")] + ["-c:a", "copy"] if ready else [
        "-map", "1:a:0?", "-c:a", "aac", "-b:a", "192k"]
    m = info["matrix"]
    tags = [x for flag, value in (("-color_trc", info["trc"]), ("-color_primaries", info["primaries"]))
            if value and value != "unknown" for x in (flag, value)]
    return subprocess.Popen(
        ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24",
         "-s", f"{info['width']}x{info['height']}", "-r", str(info["fps"]), "-i", "-", "-i", source,
         "-map", "0:v", *sound,
         "-vf", f"scale=out_color_matrix={m}:out_range=tv:{ACCURATE},pad=ceil(iw/2)*2:ceil(ih/2)*2,"
                f"setsar={info['sar']},format=yuv420p",
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-colorspace", m, "-color_range", "tv", *tags,
         # Location, device name and dates can identify people too.
         "-map_metadata", "-1", "-map_chapters", "-1", "-movflags", "+faststart", "-f", "mp4", path],
        stdin=subprocess.PIPE, stderr=log,
    )


# --- finding faces and plates --------------------------------------------------------------------


class FaceFinder:
    """Not safe to share between threads: each needs its own."""

    def __init__(self):
        self.model = cv2.FaceDetectorYN.create(str(MODELS / "face_yunet_2026may.onnx"), "", (320, 320), MIN_CONF, 0.3)

    def __call__(self, frame):
        """List of (class, confidence, x0, y0, x1, y1)."""
        # YuNet sees faces of about 10-300 px, so a second, small copy catches close-ups.
        h, w = frame.shape[:2]
        boxes, scores = [], []
        for longest in (1920, 480):
            k = min(1, longest / max(w, h))
            small = cv2.resize(frame, (round(w * k), round(h * k)), interpolation=cv2.INTER_AREA) if k < 1 else frame
            self.model.setInputSize((small.shape[1], small.shape[0]))
            rows = self.model.detect(small)[1]
            for row in rows if rows is not None else ():
                boxes.append([float(v / k) for v in row[:4]])
                scores.append(float(row[14]))
        keep = cv2.dnn.NMSBoxes(boxes, scores, MIN_CONF, 0.4) if boxes else ()
        return [("face", scores[i], *boxes[i][:2], boxes[i][0] + boxes[i][2], boxes[i][1] + boxes[i][3]) for i in keep]


class PlateFinder:
    """One copy serves every thread."""

    def __init__(self):
        options = ort.SessionOptions()
        options.intra_op_num_threads = 1  # the threads each take a whole frame instead
        options.enable_cpu_mem_arena = options.enable_mem_pattern = False  # saves memory, costs no speed
        # CPU only: on Core ML this model errors on any frame without a plate.
        self.model = ort.InferenceSession(
            str(MODELS / "plate_yolov9_s-608.onnx"), options, providers=["CPUExecutionProvider"]
        )

    def __call__(self, frame):
        """List of (class, confidence, x0, y0, x1, y1)."""
        n = 608
        h, w = frame.shape[:2]
        k = n / max(w, h)
        sw, sh = round(w * k), round(h * k)
        left, top = (n - sw) // 2, (n - sh) // 2
        canvas = np.full((n, n, 3), 114, np.uint8)
        canvas[top:top + sh, left:left + sw] = cv2.resize(frame, (sw, sh))
        tensor = canvas[..., ::-1].transpose(2, 0, 1)[None].astype(np.float32) / 255
        rows = self.model.run(None, {"images": tensor})[0]  # batch, x0, y0, x1, y1, class, confidence
        return [
            ("plate", float(r[6]), *(float((r[i] - (left, top)[(i - 1) % 2]) / k) for i in range(1, 5)))
            for r in rows if r[6] >= MIN_CONF
        ]


def detect_all(frames, classes=CLASSES):
    """Detections for every frame, in order. Frames are checked several at a time."""
    workers = max(1, min(8, (os.cpu_count() or 2) // 2))
    local = threading.local()

    def faces(frame):
        if not hasattr(local, "find"):
            local.find = FaceFinder()
        return local.find(frame)

    results, waiting = [], deque()
    # Finding faces is much quicker, and every extra copy of that model costs 0.2 GB.
    with ThreadPoolExecutor(max(1, workers * 3 // 8)) as face_pool, ThreadPoolExecutor(workers) as plate_pool:
        jobs = {"face": (face_pool, faces), "plate": (plate_pool, PlateFinder() if "plate" in classes else None)}
        for frame in frames:
            waiting.append([pool.submit(find, frame) for pool, find in (jobs[c] for c in classes)])
            if len(waiting) >= workers * 2:  # keeps memory flat on long videos
                results.append([d for job in waiting.popleft() for d in job.result()])
        results += [[d for job in w for d in job.result()] for w in waiting]
    return results


# --- following them between frames ---------------------------------------------------------------


def link(detections, max_gap):
    """Group detections of the same thing into tracks: {"class", "hits": [(frame, confidence, box)]}."""
    done, live = [], []
    for n, found in enumerate(detections):
        done += [t for t in live if n - t["hits"][-1][0] > max_gap]
        live = [t for t in live if n - t["hits"][-1][0] <= max_gap]
        pairs = []
        for i, (cls, _, *box) in enumerate(found):
            for j, t in enumerate(live):
                if t["class"] == cls and (d := _distance(box, t["hits"][-1][2])) < 1:
                    pairs.append((d, i, j))
        used_i, used_j = set(), set()
        for _, i, j in sorted(pairs):
            if i not in used_i and j not in used_j:
                used_i.add(i), used_j.add(j)
                live[j]["hits"].append((n, found[i][1], found[i][2:]))
        live += [{"class": f[0], "hits": [(n, f[1], f[2:])]} for i, f in enumerate(found) if i not in used_i]
    return done + live


def _distance(a, b):
    """Distance between centres in box sizes; infinite when the sizes are too different to be the same thing."""
    size_a, size_b = max(a[2] - a[0], a[3] - a[1]), max(b[2] - b[0], b[3] - b[1])
    if max(size_a, size_b) > 2 * min(size_a, size_b):
        return float("inf")
    dx, dy = (a[0] + a[2] - b[0] - b[2]) / 2, (a[1] + a[3] - b[1] - b[3]) / 2
    return (dx * dx + dy * dy) ** 0.5 / max(size_a, size_b)


def plan_masks(tracks, total, hold, padding):
    """What to cover in each frame: (boxes per frame, set of frames a person should check)."""
    masks, check = [[] for _ in range(total)], set()

    def cover(n, box, unsure):
        if 0 <= n < total:
            px, py = (box[2] - box[0]) * padding, (box[3] - box[1]) * padding
            masks[n].append((box[0] - px, box[1] - py, box[2] + px, box[3] + py))
            if unsure:
                check.add(n)

    for t in tracks:
        hits = t["hits"]
        # Flag a clear subject turning faint or vanishing. Things that were only ever faint are mostly
        # false alarms: they are covered and listed in the report, but flagging them would bury the rest.
        clear = max(h[1] for h in hits) >= SURE_CONF
        for n, conf, box in hits:
            cover(n, box, clear and conf < SURE_CONF)
        for (n0, _, a), (n1, _, b) in zip(hits, hits[1:]):
            for n in range(n0 + 1, n1):
                f = (n - n0) / (n1 - n0)
                cover(n, [p + (q - p) * f for p, q in zip(a, b)], clear)
        # Before the first sighting and after the last, cover where it was and where it was heading.
        for (n0, _, box), (n1, _, near), step in ((hits[0], hits[min(3, len(hits) - 1)], -1),
                                                  (hits[-1], hits[max(-4, -len(hits))], 1)):
            speed = [(p - q) / abs(n1 - n0) if n1 != n0 else 0 for p, q in zip(box, near)]
            for i in range(1, hold + 1):
                moved = [p + s * i for p, s in zip(box, speed)]
                cover(n0 + step * i, (min(box[0], moved[0]), min(box[1], moved[1]),
                                      max(box[2], moved[2]), max(box[3], moved[3])), False)
    return masks, check


# --- covering them -------------------------------------------------------------------------------


def redact(frame, boxes, style):
    """Overwrite the pixels inside each box. Nothing of the original detail is kept."""
    h, w = frame.shape[:2]
    for x0, y0, x1, y1 in boxes:
        x0, y0, x1, y1 = max(0, int(x0)), max(0, int(y0)), min(w, int(np.ceil(x1))), min(h, int(np.ceil(y1)))
        if x1 <= x0 or y1 <= y0:
            continue
        area = frame[y0:y1, x0:x1]
        if style == "solid":
            area[:] = 0
            continue
        # At most 6 blocks along the longer side, whatever the size, so close-ups are hidden too.
        k = 6 / max(x1 - x0, y1 - y0)
        cells = (max(1, round((x1 - x0) * k)), max(1, round((y1 - y0) * k)))
        small = cv2.resize(area, cells, interpolation=cv2.INTER_AREA)
        smooth = cv2.INTER_NEAREST if style == "mosaic" else cv2.INTER_CUBIC
        area[:] = cv2.resize(cv2.GaussianBlur(small, (3, 3), 0) if style == "gaussian" else small,
                             (x1 - x0, y1 - y0), interpolation=smooth)


def spans(frames, fps):
    """Turn frame numbers into [start, end] times in seconds, joining any less than half a second apart."""
    out = []
    for n in sorted(frames):
        if out and n - out[-1][1] <= fps / 2:
            out[-1][1] = n
        else:
            out.append([n, n])
    return [[round(float(a / fps), 2), round(float((b + 1) / fps), 2)] for a, b in out]


def drawn_boxes(blurs, total, width, height):
    """Boxes per frame for blurs a person drew.

    Each blur is {"start", "end", "points": [[frame, x0, y0, x1, y1], ...]}, with positions from 0 to 1 across the
    picture. Between points the box moves in a straight line; before the first and after the last it stays put.
    """
    masks = [[] for _ in range(total)]
    for b in blurs:
        points = np.array(sorted(b["points"]), dtype=float)
        if points.ndim != 2 or points.shape[1] != 5 or not np.isfinite(points).all():
            raise ValueError("A blur needs at least one position, as a frame and four numbers.")
        x0, y0, x1, y1 = points[:, 1:].T
        if points[:, 1:].min() < 0 or points[:, 1:].max() > 1 or (x1 <= x0).any() or (y1 <= y0).any():
            raise ValueError("A blur is outside the picture.")
        start, end = int(b["start"]), int(b["end"])
        if not 0 <= start <= end < total:
            raise ValueError("A blur starts or ends outside the video.")
        for n in range(start, end + 1):
            box = [np.interp(n, points[:, 0], side) for side in (x0, y0, x1, y1)]
            masks[n].append((box[0] * width, box[1] * height, box[2] * width, box[3] * height))
    return masks


def write_video(src, path, info, masks, style, progress=None):
    """Write the video again with the boxes in masks (one list per frame) covered."""
    with tempfile.TemporaryFile() as log:
        writer = open_writer(str(path.resolve()), src, info, log)
        written = 0
        try:
            for frame in read_frames(src, info):
                if written >= len(masks):
                    raise RuntimeError("The video decoded differently the second time. Nothing was saved.")
                frame = frame.copy()
                redact(frame, masks[written], style)
                writer.stdin.write(frame)
                written += 1
                if progress:
                    progress(written)
            writer.stdin.close()
        except BrokenPipeError:
            pass  # ffmpeg stopped early; its exit code and log are reported below
        except BaseException:
            writer.kill()
            raise
        finally:
            code = writer.wait()
        if code or written != len(masks):
            log.seek(0)
            raise RuntimeError(f"The video could not be written. {log.read().decode(errors='replace').strip()}")


def blur_video(source, output, classes=CLASSES, style="mosaic", hold=5, padding=0.15, overwrite=False, say=print):
    source, output = Path(source), Path(output)
    report_path = output.with_suffix(".json")
    if not source.is_file():
        raise ValueError(f"{source} does not exist.")
    if output.exists() and output.samefile(source):
        raise ValueError("The output would replace the original video. Choose another name.")
    if not overwrite and (taken := [p for p in (output, report_path) if p.exists()]):
        raise ValueError(f"{taken[0]} already exists. Pass --overwrite to replace it.")
    # A leading dash in a file name would read as an ffmpeg option.
    src = str(source.resolve())
    info, problems = probe(src), []

    ready = [a for a in info["audio"] if a in MP4_AUDIO]
    dropped = [a for a in info["audio"] if a not in MP4_AUDIO] if ready else info["audio"][1:]
    say("Looking for " + " and ".join(f"{c}s" for c in classes) + "...")
    detections = detect_all(read_frames(src, info, problems), classes)
    total = len(detections)
    if not total:
        raise ValueError(f"No frames could be decoded from {source}.")
    tracks = link(detections, max_gap=round(info["fps"]))
    masks, check = plan_masks(tracks, total, hold, padding)

    say(f"Covering {len(tracks)} tracked faces and plates in {total} frames...")
    output.parent.mkdir(parents=True, exist_ok=True)
    # Written under another name first, so an interrupted run never leaves a video that looks finished.
    partial = output.with_name(f".{output.stem}.partial.mp4")
    try:
        write_video(src, partial, info, masks, style)
        report = {
            "source": source.name,
            "output": output.name,
            "total_frames": total,
            "fps": round(float(info["fps"]), 3),
            "settings": {"classes": list(classes), "style": style, "hold_frames": hold, "padding": padding},
            "redacted_regions": [
                {"class": t["class"], "start": round(float(t["hits"][0][0] / info["fps"]), 2),
                 "end": round(float((t["hits"][-1][0] + 1) / info["fps"]), 2),
                 "lowest_confidence": round(min(h[1] for h in t["hits"]), 2),
                 "highest_confidence": round(max(h[1] for h in t["hits"]), 2)}
                for t in sorted(tracks, key=lambda t: t["hits"][0][0])
            ],
            "flagged_timestamps": spans(check, info["fps"]),
            "decode_problems": problems,
            "audio_tracks_dropped": dropped,
            "note": "Flagged times are where the tool was unsure. It cannot list what it missed entirely, "
                    "so watch the whole video before sharing it.",
        }
        report_path.write_text(json.dumps(report, indent=2) + "\n")
        partial.replace(output)
    finally:
        partial.unlink(missing_ok=True)
    return report


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("video", type=Path)
    p.add_argument("--out", type=Path, help="default: redacted_<name>.mp4 next to the video")
    p.add_argument("--only", choices=CLASSES, help="blur only faces or only plates")
    p.add_argument("--style", choices=STYLES, default="mosaic")
    p.add_argument("--padding", type=float, default=0.15, help="extra cover on each side, as a share of the box")
    p.add_argument("--hold", type=int, default=5, help="frames to keep covering before and after each sighting")
    p.add_argument("--overwrite", action="store_true")
    a = p.parse_args(argv)
    if a.padding < 0 or a.hold < 0:
        p.error("--padding and --hold cannot be negative")
    out = a.out or a.video.with_name(f"redacted_{a.video.stem}.mp4")
    if out.suffix.lower() != ".mp4":
        p.error("--out must end in .mp4")
    try:
        report = blur_video(a.video, out, (a.only,) if a.only else CLASSES, a.style, a.hold, a.padding, a.overwrite)
    except FileNotFoundError as e:
        sys.exit(f"{e.filename} was not found. Install ffmpeg first (macOS: brew install ffmpeg).")
    except (ValueError, RuntimeError, OSError) as e:
        sys.exit(f"Error: {e}")
    print(f"Saved {out} and {out.with_suffix('.json').name}")
    if report["decode_problems"]:
        print("Warning: part of the video was damaged:", report["decode_problems"][0])
    if report["audio_tracks_dropped"]:
        print("Left out extra audio tracks:", ", ".join(report["audio_tracks_dropped"]))
    if times := report["flagged_timestamps"]:
        print("Check these times first (seconds):", ", ".join(f"{a}-{b}" for a, b in times))
    print("Watch the whole video before sharing it: the tool cannot tell you what it missed.")


if __name__ == "__main__":
    main()
