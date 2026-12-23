"""Build the sample clip and its exact labels from public-domain pictures (see CREDITS.md).

No bystander appears in it: the faces are paintings, and the plate numbers are invented and
pasted over plates the photographers had already blanked out.
"""

import json
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import cv2
import numpy as np

HERE = Path(__file__).parent
W, H, FPS, SECONDS = 1920, 1080, 30, 16
PILLARS = ((620, 700), (1330, 1400))  # things pass behind these

# Face boxes (x, y, w, h): the detector's own, on the large still picture, then checked by eye.
FACES = json.loads((HERE / "source/faces.json").read_text())
# Plate corners, read off the picture by eye, and the invented number.
PLATES = json.loads((HERE / "source/plates.json").read_text())

# picture, first and last second, start (x, y, height), end (x, y, height); x and y are the centre
SCENE = [
    ("girl", 0, 6, (-150, 300, 420), (2050, 330, 420)),
    ("car1", 0, 7, (2200, 800, 420), (-300, 780, 480)),
    ("mona", 1, 8, (300, 1300, 380), (420, -250, 380)),
    ("durer", 4, 10, (2050, 260, 200), (-100, 300, 260)),
    ("car2", 3, 11, (-300, 820, 380), (2250, 800, 420)),
    ("ginevra", 5, 9, (1650, 330, 120), (1500, 420, 900)),
    ("car3", 8, 14, (2200, 780, 520), (-350, 800, 460)),
    ("raphael", 8, 10, (-150, 280, 330), (2070, 260, 330)),
    ("rembrandt", 9, 16, (960, 300, 260), (980, 420, 1500)),
    ("car4", 11, 16, (-300, 850, 330), (1500, 820, 420)),
    ("ermine", 11, 16, (1700, 200, 150), (1650, 300, 300)),
    ("vangogh", 12, 16, (200, 250, 260), (330, 260, 300)),
]


def paste_plate(image, corners, text):
    plate = np.full((110, 520, 3), 240, np.uint8)
    cv2.rectangle(plate, (3, 3), (516, 106), (30, 30, 30), 3)
    (tw, th), _ = cv2.getTextSize(text, cv2.FONT_HERSHEY_DUPLEX, 2.6, 6)
    cv2.putText(plate, text, ((520 - tw) // 2, (110 + th) // 2), cv2.FONT_HERSHEY_DUPLEX, 2.6, (25, 25, 25), 6, cv2.LINE_AA)
    warp = cv2.getPerspectiveTransform(np.float32([[0, 0], [520, 0], [520, 110], [0, 110]]), np.float32(corners))
    size = image.shape[1::-1]
    area = cv2.warpPerspective(np.full(plate.shape[:2], 255, np.uint8), warp, size) > 127
    image[area] = cv2.warpPerspective(plate, warp, size, flags=cv2.INTER_AREA)[area]


def load():
    cards = {}
    for name, (x, y, w, h) in FACES.items():
        cards[name] = ("face", cv2.imread(str(HERE / f"source/{name}.jpg")), (x, y, x + w, y + h))
    for name, (corners, text) in PLATES.items():
        image = cv2.imread(str(HERE / f"source/{name}.jpg"))
        paste_plate(image, corners, text)
        xs, ys = zip(*corners)
        cards[name] = ("plate", image, (min(xs), min(ys), max(xs), max(ys)))
    return cards


def main():
    cards, labels, rng = load(), [], np.random.default_rng(1)
    wall = np.linspace(150, 95, H)[:, None, None] * np.array([0.95, 1, 1.03])
    wall = np.repeat(wall, W, 1).astype(np.uint8)
    noise = [rng.normal(0, 4, (H, W, 1)).astype(np.int8) for _ in range(4)]
    out = subprocess.Popen(
        ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
         "-f", "lavfi", "-i", f"sine=frequency=330:duration={SECONDS}", "-vf", "scale=out_color_matrix=bt709,format=yuv420p",
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "25", "-colorspace", "bt709", "-c:a", "aac", "-b:a", "64k", "-shortest",
         str(HERE.parent / "assets/sample.mp4")], stdin=subprocess.PIPE)
    def draw(n):
        frame, owner, found, rows = wall.copy(), np.zeros((H, W), np.uint8), [], []
        for i, (name, t0, t1, a, b) in enumerate(SCENE, 1):
            f = (n / FPS - t0) / (t1 - t0)
            if not 0 <= f < 1:
                continue
            cls, image, box = cards[name]
            cx, cy, height = (p + (q - p) * f for p, q in zip(a, b))
            cy += 12 * np.sin(n / 7 + i)  # a little camera shake
            k = height / image.shape[0]
            left, top = cx - image.shape[1] * k / 2, cy - height / 2
            move = np.float32([[k, 0, left], [0, k, top]])
            # Shrink first: warping straight down to a small size leaves jagged edges.
            half = cv2.resize(image, None, fx=max(k, .05), fy=max(k, .05), interpolation=cv2.INTER_AREA) if k < 1 else image
            move = np.float32([[1, 0, left], [0, 1, top]]) if k < 1 else move
            speed = int(abs(b[0] - a[0]) / (t1 - t0) / FPS / 2)
            if speed > 2:
                half = cv2.blur(half, (speed, 1))
            on = cv2.warpAffine(np.full(half.shape[:2], 255, np.uint8), move, (W, H)) > 127
            frame[on] = cv2.warpAffine(half, move, (W, H))[on]
            owner[on] = i
            found.append((i, cls, [left + box[0] * k, top + box[1] * k, left + box[2] * k, top + box[3] * k]))
        for x0, x1 in PILLARS:
            frame[:, x0:x1], owner[:, x0:x1] = (70, 75, 80), 0
        for i, cls, (x0, y0, x1, y1) in found:
            # Label only what a viewer can see: not the part behind a pillar or another picture.
            left, top = max(0, round(x0)), max(0, round(y0))
            seen = owner[top:max(0, round(y1)), left:max(0, round(x1))] == i
            if np.count_nonzero(seen) >= 0.5 * (x1 - x0) * (y1 - y0):
                ys, xs = np.nonzero(seen)
                rows.append([n, i, cls, *(int(v) for v in (left + xs.min(), top + ys.min(), left + xs.max() + 1, top + ys.max() + 1))])
        return np.clip(frame.astype(np.int16) + noise[n % 4], 0, 255).astype(np.uint8), rows

    batch = 16  # frames drawn at once, few enough to keep memory low
    with ThreadPoolExecutor(8) as pool:
        for first in range(0, SECONDS * FPS, batch):
            for frame, rows in pool.map(draw, range(first, min(first + batch, SECONDS * FPS))):
                out.stdin.write(frame)
                labels += rows
    out.stdin.close()
    if out.wait():
        raise SystemExit("ffmpeg could not write the sample clip")
    (HERE / "labels.json").write_text("[\n" + ",\n".join(json.dumps(r) for r in labels) + "\n]\n")
    print(f"{SECONDS * FPS} frames, {len(labels)} labelled faces and plates")


if __name__ == "__main__":
    main()
