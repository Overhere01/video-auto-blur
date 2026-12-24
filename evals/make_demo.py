"""Build the public demo in docs/: the real page, showing the real result for the sample clip."""

import json
import subprocess
import tempfile
from pathlib import Path

from auto_blur import CLASSES, probe
from page import PAGE, Job

ROOT = Path(__file__).parent.parent
DOCS = ROOT / "docs"
REPO = "https://github.com/Overhere01/video-auto-blur"
INTRO = f"""  <section class="card" style="margin-bottom:16px">
    <h2>Try it on a sample</h2>
    <p>This tool finds the faces and license plates in a video and covers them. Play the sample, then fix the result yourself:
      draw a box over anything on the <b>After</b> video, or press <b>Remove wrong blurs</b> and click one off.</p>
    <p class="soft" style="margin:0">The people are paintings and the plate numbers are invented (<a href="{REPO}/blob/main/evals/CREDITS.md">credits</a>).
      To blur your own video, <a href="{REPO}#quick-start">get the free tool</a>. It runs on your computer, so your video is never uploaded.</p>
  </section>
"""


def html():
    page = PAGE.read_text()
    for old, new in (
        ("<title>Video blur</title>", '<title>Video blur demo</title>\n<meta name="description" content="Compare a video before '
                                      'and after its faces and license plates are blurred, and fix the result yourself.">'),
        ("</style>", "#again, #save { display: none; } .view { height: auto; aspect-ratio: 16 / 9; } a { color: var(--go); }\n</style>"),
        ('<span id="file"></span>', f'<span id="file"></span>\n  <a href="{REPO}">Get the tool on GitHub</a>'),
        ("<main>\n", "<main>\n" + INTRO),
        ('"/before.mp4?"', '"before.mp4?"'),
        ('"/after.mp4?"', '"after.mp4?"'),
        ("<script>\n", '<script src="demo.js"></script>\n<script>\n'),
    ):
        if page.count(old) != 1:
            raise ValueError(f"page.html has changed: expected exactly one {old!r}")
        page = page.replace(old, new)
    return page


def main():
    with tempfile.TemporaryDirectory() as folder:
        job = Job(folder)
        job.source.write_bytes((ROOT / "assets/sample.mp4").read_bytes())
        job.info, job.name = probe(str(job.source)), "sample.mp4"
        job.blur(CLASSES)
        job.state = "ready"
        for video in (job.before, job.after):  # smaller, so the page opens quickly
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", video, "-vf", "scale=1280:-2", "-c:v", "libx264", "-crf", "25",
                            "-preset", "slow", "-g", "30", "-c:a", "copy", "-movflags", "+faststart", DOCS / video.name], check=True)
        (DOCS / "status.json").write_text(json.dumps(job.summary()))
        (DOCS / "found.json").write_text(json.dumps(job.boxes(), separators=(",", ":")))
    (DOCS / "index.html").write_text(html())


if __name__ == "__main__":
    main()
