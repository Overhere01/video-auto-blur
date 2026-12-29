"""A page for comparing a video before and after blurring, and covering what was missed. Served only to this computer."""

import argparse
import json
import re
import shutil
import signal
import sys
import tempfile
import threading
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, unquote, urlparse
from urllib.request import urlopen

import cv2

from auto_blur import CLASSES, STYLES, detect_all, drawn_boxes, link, plan_masks, probe, read_frames, spans, write_video

HOLD, PADDING = 5, 0.15  # the same as the command
PAGE = Path(__file__).parent / "page.html"


class Stopped(Exception):
    pass


class Job:
    """The one video being worked on. Everything lives in a temporary folder that is deleted on exit."""

    def __init__(self, folder):
        self.folder, self.lock = Path(folder), threading.Lock()
        self.source, self.before, self.after = (self.folder / n for n in ("video", "before.mp4", "after.mp4"))
        self.clear()

    def clear(self):
        self.state, self.name, self.error, self.step = "empty", "", "", ""
        self.done = self.total = self.version = 0
        self.info, self.style, self.stop = None, "mosaic", False
        self.found, self.removed, self.blurs, self.problems = [], [], [], []
        self.origin, self.saved = None, 0  # used by mcp_server.py: the file it came from, the last version saved
        for old in self.folder.iterdir():
            old.unlink()

    def load(self, name, size, copy):
        """Take a new video. copy(f) writes it into the open file f."""
        if self.state == "running":
            raise ValueError("Stop the current video first.")
        if size * 4 > shutil.disk_usage(self.folder).free * 0.9:  # this copy, before, after and a new after
            raise ValueError("There is not enough free disk space to work on this video.")
        self.clear()
        try:
            with self.source.open("wb") as f:
                copy(f)
            self.info = probe(str(self.source))
        except (ValueError, KeyError) as e:
            self.clear()
            raise ValueError("That file is not a video that can be read.") from e
        video = cv2.VideoCapture(str(self.source))
        self.total = max(0, int(video.get(cv2.CAP_PROP_FRAME_COUNT)))  # an estimate, for the progress bar
        video.release()
        self.name, self.state = name, "loaded"

    def summary(self):
        ready = self.state == "ready"
        return {
            "state": self.state, "name": self.name, "error": self.error, "step": self.step, "done": self.done,
            "total": self.total, "version": self.version, "problems": self.problems,
            "fps": float(self.info["fps"]) if self.info else 0,
            "blurs": self.blurs if ready else [], "removed": self.removed if ready else [],
            "check": self.check() if ready else [],
        }

    def kept(self):
        return [f for i, f in enumerate(self.found) if i not in set(self.removed)]

    def check(self):
        """Times a person should look at, leaving out blurs already removed."""
        return spans({first + n for first, _, unsure in self.kept() for n in unsure}, self.info["fps"])

    def masks(self, removed=()):
        masks, removed = [[] for _ in range(self.total)], set(removed)
        for i, (first, boxes, _) in enumerate(self.found):
            if i not in removed:
                for n, box in enumerate(boxes, first):
                    masks[n].append(box)
        return masks

    def boxes(self):
        """Every blur the tool made: its first frame, then one box per frame, from 0 to 1 across the picture."""
        size = (self.info["width"], self.info["height"]) * 2
        return [{"start": first, "boxes": [[round(min(1, max(0, v / s)), 4) for v, s in zip(box, size)] for box in boxes]}
                for first, boxes, _ in self.found]

    def progress(self, n):
        self.done = n
        self.alive()

    def alive(self, _=0):
        if self.stop:
            raise Stopped

    def attempt(self, work, fallback):
        """Run in the background. Whatever goes wrong, the page must say so and not wait for ever."""
        self.stop, self.error, self.done, self.state = False, "", 0, "running"

        def run():
            try:
                work()
                self.state = "ready"
            except Stopped:
                self.state = fallback
            except Exception as e:
                self.error = str(e) or type(e).__name__
                self.state = fallback

        threading.Thread(target=run, daemon=True).start()

    def blur(self, classes):
        """Find faces and plates, then make both videos the same way so that they match frame for frame."""
        src, self.problems = str(self.source.resolve()), []

        def watched():
            for n, frame in enumerate(read_frames(src, self.info, self.problems), 1):
                self.progress(n)
                yield frame

        self.step = "Finding faces and plates"
        detections = detect_all(watched(), classes)
        if not detections:
            raise ValueError("No frames could be read from this video.")
        self.total, self.done, self.step = len(detections), 0, "Making the two videos"
        self.found = [plan_one(t, self.total) for t in link(detections, round(self.info["fps"]))]
        with ThreadPoolExecutor(2) as pool:
            jobs = [pool.submit(write_video, src, self.before, self.info, [[]] * self.total, self.style, self.alive),
                    pool.submit(write_video, src, self.after, self.info, self.masks(), self.style, self.progress)]
            for job in jobs:
                job.result()
        self.version += 1

    def change(self, blurs, removed):
        """Make the blurred video again with a person's changes. The old one stays until this is finished."""
        if any(type(i) is not int or not 0 <= i < len(self.found) for i in removed):
            raise ValueError("A blur to remove is not in this video.")
        drawn = drawn_boxes(blurs, self.total, self.info["width"], self.info["height"])
        masks = [found + extra for found, extra in zip(self.masks(removed), drawn)]
        new = self.folder / "next.mp4"

        def work():
            write_video(str(self.source.resolve()), new, self.info, masks, self.style, self.progress)
            new.replace(self.after)
            self.blurs, self.removed, self.version = blurs, removed, self.version + 1

        self.step = "Making your changes"
        self.attempt(work, "ready")


def plan_one(track, total):
    """Cover for one tracked thing: (first frame, a box for each frame from there, which of those to check)."""
    hits = track["hits"]
    first, end = max(0, hits[0][0] - HOLD), min(total, hits[-1][0] + HOLD + 1)
    masks, unsure = plan_masks([{**track, "hits": [(n - first, *rest) for n, *rest in hits]}], end - first, HOLD, PADDING)
    return first, [box for boxes in masks for box in boxes], unsure


class Handler(BaseHTTPRequestHandler):
    job = None

    def log_message(self, *args):
        pass

    def head(self, code, kind, size, **headers):
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(size))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; frame-ancestors 'none'")
        for name, value in headers.items():
            self.send_header(name.replace("_", "-"), value)
        self.end_headers()

    def reply(self, body, kind="application/json", code=200):
        if kind == "application/json":
            body = json.dumps(body).encode()
        self.head(code, kind, len(body))
        self.wfile.write(body)

    def fail(self, message, code=400):
        self.close_connection = True  # some of the request may still be unread
        self.reply({"error": message}, code=code)

    def trusted(self):
        """Refuse other websites: a page open in the same browser could otherwise reach this server."""
        port = self.server.server_address[1]
        hosts = (f"127.0.0.1:{port}", f"localhost:{port}")
        origin = self.headers.get("Origin")
        return self.headers.get("Host") in hosts and (
            origin in [f"http://{h}" for h in hosts] if self.command == "POST" else True)

    def send_video(self, path, **headers):
        """Send the part the browser asks for; without this it cannot skip to a moment."""
        with path.open("rb") as f:
            size = path.stat().st_size
            start, end, code = 0, size - 1, 200
            if m := re.fullmatch(r"bytes=(\d+)-(\d*)", self.headers.get("Range", "")):
                start, end, code = int(m[1]), min(size - 1, int(m[2] or size - 1)), 206
                if start > end:
                    return self.head(416, "video/mp4", 0, Content_Range=f"bytes */{size}")
                headers["Content_Range"] = f"bytes {start}-{end}/{size}"
            self.head(code, "video/mp4", end - start + 1, Accept_Ranges="bytes", **headers)
            f.seek(start)
            left = end - start + 1
            while left and (part := f.read(min(left, 1 << 20))):
                self.wfile.write(part)
                left -= len(part)

    def do_GET(self):
        if not self.trusted():
            return self.fail("Not allowed.", 403)
        path, job = urlparse(self.path).path, self.job
        try:
            if path == "/":
                self.reply(PAGE.read_bytes(), "text/html; charset=utf-8")
            elif path == "/status":
                self.reply(job.summary())
            elif path == "/found" and job.state == "ready":
                self.reply(job.boxes())
            elif path == "/before.mp4" and job.state == "ready":
                self.send_video(job.before)
            elif path == "/after.mp4" and job.state == "ready":
                self.send_video(job.after)
            elif path == "/download" and job.state == "ready":
                name = quote(f"redacted_{Path(job.name).stem}.mp4")
                self.send_video(job.after, Content_Disposition=f"attachment; filename*=UTF-8''{name}")
            else:
                self.fail("Not found.", 404)
        except ConnectionError:
            pass  # browsers drop a video request whenever the person skips

    def do_POST(self):
        if not self.trusted():
            return self.fail("Not allowed.", 403)
        try:
            size = int(self.headers.get("Content-Length", ""))
        except ValueError:
            return self.fail("Missing length.", 411)
        try:
            with self.job.lock:
                if self.path == "/video":
                    self.take_video(size)
                elif size > 1_000_000:
                    return self.fail("Too large.", 413)
                else:
                    self.act(self.path, json.loads(self.rfile.read(size) or b"{}"))
            self.reply(self.job.summary())
        except (ValueError, KeyError, IndexError, TypeError, AttributeError, OverflowError, OSError) as e:
            self.fail(str(e) or "That did not work.")

    def take_video(self, size):
        def copy(f):
            left = size
            while left and (part := self.rfile.read(min(left, 1 << 20))):
                f.write(part)
                left -= len(part)
            if left:
                raise ValueError("The upload was cut short.")

        self.job.load(unquote(self.headers.get("X-Name", "video"))[:200], size, copy)

    def act(self, path, data):
        job = self.job
        if path == "/run":
            if job.state != "loaded":
                raise ValueError("Add a video first.")
            if data["style"] not in STYLES or data["only"] not in ("", *CLASSES):
                raise ValueError("Choose what to cover and how.")
            job.style, classes = data["style"], (data["only"],) if data["only"] else CLASSES
            job.attempt(lambda: job.blur(classes), "loaded")
        elif path == "/changes":
            if job.state != "ready":
                raise ValueError("The video is not ready yet.")
            if len(data["blurs"]) > 200:
                raise ValueError("That is more than 200 blurs.")
            job.change([{k: b[k] for k in ("start", "end", "points")} for b in data["blurs"]], data["removed"])
        elif path == "/stop":
            job.stop = True
        else:
            raise ValueError("Unknown request.")


def serve(folder, port=0):
    handler = type("LocalHandler", (Handler,), {"job": Job(folder)})
    return ThreadingHTTPServer(("127.0.0.1", port), handler)  # this computer only


def already_open(address):
    try:
        with urlopen(address, timeout=3) as page:
            return b"<title>Video blur</title>" in page.read()
    except (OSError, HTTPException):
        return False


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--port", type=int, default=8766)
    p.add_argument("--no-browser", action="store_true", help="don't open the page automatically")
    a = p.parse_args()
    address = f"http://127.0.0.1:{a.port}"
    if missing := [t for t in ("ffmpeg", "ffprobe") if not shutil.which(t)]:
        sys.exit(f"{missing[0]} was not found. Install ffmpeg first (macOS: brew install ffmpeg).")
    signal.signal(signal.SIGTERM, lambda *_: sys.exit())  # so the temporary folder is deleted then too
    with tempfile.TemporaryDirectory(prefix="blur-", ignore_cleanup_errors=True) as folder:
        try:
            server = serve(folder, a.port)
        except OSError as e:
            if already_open(address):
                print(f"The page is already running, so nothing new was started: {address}")
                if not a.no_browser:
                    webbrowser.open(address)
                return
            sys.exit(f"Could not start on port {a.port}: {e.strerror}. Try --port with another number.")
        print(f"Blur page: {address}\nPress Ctrl+C to stop. The working copies of your video are deleted then.")
        if not a.no_browser:
            webbrowser.open(address)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            server.RequestHandlerClass.job.stop = True


if __name__ == "__main__":
    main()
