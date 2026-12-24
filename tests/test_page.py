"""The page's server: the whole flow with a hand-drawn blur, then everything it must refuse."""

import json
import socket
import subprocess
import sys
import threading
import time
from http.client import HTTPConnection
from pathlib import Path

import numpy as np
import pytest

import page
from auto_blur import drawn_boxes, plan_masks, probe, read_frames
from evals import make_demo

SAMPLE = Path(__file__).parent.parent / "assets/sample.mp4"
RUN = {"only": "", "style": "mosaic"}


@pytest.fixture
def ask(tmp_path):
    (tmp_path / "job").mkdir()
    server = page.serve(tmp_path / "job")
    threading.Thread(target=server.serve_forever, daemon=True).start()
    home = f"127.0.0.1:{server.server_address[1]}"

    def ask(path, body=None, **headers):
        c = HTTPConnection(home, timeout=30)
        data = json.dumps(body) if isinstance(body, dict) else body
        c.request("GET" if body is None else "POST", path, data, {"Host": home, "Origin": f"http://{home}"} | headers)
        r = c.getresponse()
        text = r.read()
        return r.status, json.loads(text) if r.headers["Content-Type"] == "application/json" else text

    ask.job, ask.port = server.RequestHandlerClass.job, server.server_address[1]
    yield ask
    server.shutdown()
    server.server_close()


@pytest.fixture
def clip(tmp_path):
    path = tmp_path / "clip.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-ss", "10", "-i", SAMPLE, "-t", "1", "-vf", "scale=960:-2", path], check=True)
    return path.read_bytes()


def finish(ask):
    for _ in range(300):
        if (state := ask("/status")[1])["state"] != "running":
            return state
        time.sleep(0.1)
    raise AssertionError("still running")


def frames(path):
    return [f.astype(int) for f in read_frames(str(path), probe(str(path)))]


def test_compare_then_cover_something_missed(ask, clip, tmp_path):
    state = ask("/video", clip, **{"X-Name": "my%20clip.mov"})[1]
    assert (state["state"], state["name"]) == ("loaded", "my clip.mov")
    assert ask("/run", RUN)[1]["state"] == "running" and ask("/video", clip)[0] == 400
    state = finish(ask)
    assert state["state"] == "ready" and state["total"] == 30, state["error"]
    before, after = frames(ask.job.before), frames(ask.job.after)
    assert len(before) == len(after) == 30
    face = (slice(95, 125), slice(475, 510))
    assert np.abs(before[15][face] - after[15][face]).mean() > 5

    # Cover a patch of plain wall with a box that moves right, in frames 10 to 20 only.
    blur = {"start": 10, "end": 20, "points": [[20, 0.2, 0, 0.3, 0.2], [10, 0, 0, 0.1, 0.2]]}
    ask.job.style = "solid"
    assert ask("/changes", {"blurs": [blur], "removed": []})[1]["state"] == "running"
    state = finish(ask)
    assert state["version"] == 2 and state["blurs"] == [blur], state["error"]
    new = frames(ask.job.after)
    dark = lambda n, x: new[n][20:80, x:x + 60].mean() < 25  # noqa: E731
    assert dark(10, 15) and dark(15, 110) and dark(20, 210)
    assert not dark(9, 15) and not dark(21, 210) and not dark(15, 15)

    code, whole = ask("/download")
    assert code == 200 and whole == ask.job.after.read_bytes()
    assert ask("/after.mp4", Range="bytes=5-9") == (206, whole[5:10])
    assert ask("/after.mp4", Range=f"bytes={len(whole)}-")[0] == 416

    for bad in ({"start": 0, "end": 30}, {"start": -1}, {"points": []}, {"points": [[0, 0, 0, 2, 1]]},
                {"points": [[0, 0.5, 0, 0.5, 1]]}, {"points": [[0, 0, 0, float("nan"), 1]]}, {"points": "x"}):
        assert ask("/changes", {"blurs": [blur | bad], "removed": []})[0] == 400, bad
    assert ask("/status")[1]["state"] == "ready" and ask.job.after.read_bytes() == whole


def test_stopping_an_update_keeps_the_finished_video(ask, clip, monkeypatch):
    ask("/video", clip)
    ask("/run", RUN)
    finish(ask)
    old = ask.job.after.read_bytes()
    real = page.write_video
    monkeypatch.setattr(page, "write_video", lambda *a: (setattr(ask.job, "stop", True), real(*a)))
    ask("/changes", {"blurs": [], "removed": []})
    state = finish(ask)
    assert (state["state"], state["version"]) == ("ready", 1) and ask.job.after.read_bytes() == old


def test_remove_a_wrong_blur_and_put_it_back(ask, clip):
    ask("/video", clip)
    ask("/run", RUN)
    finish(ask)
    before, after = frames(ask.job.before), frames(ask.job.after)
    face = (slice(95, 125), slice(475, 510))  # Rembrandt, standing in for a wrong blur
    found = ask("/found")[1]
    h, w = before[0].shape[:2]
    over = [i for i, f in enumerate(found) if f["start"] <= 15 < f["start"] + len(f["boxes"])
            and (b := f["boxes"][15 - f["start"]])[0] * w < 510 and b[2] * w > 475 and b[1] * h < 125 and b[3] * h > 95]
    assert over
    assert ask("/changes", {"blurs": [], "removed": over})[0] == 200
    state = finish(ask)
    assert state["removed"] == over, state["error"]
    shown = frames(ask.job.after)
    assert np.abs(shown[15][face] - before[15][face]).mean() < 1.5
    ask("/changes", {"blurs": [], "removed": []})
    assert finish(ask)["removed"] == []
    assert np.abs(frames(ask.job.after)[15] - after[15]).mean() < 0.1
    for bad in ([len(found)], [-1], [True], ["0"], None):
        assert ask("/changes", {"blurs": [], "removed": bad})[0] == 400, bad


def test_planning_one_at_a_time_covers_the_same():
    tracks = [{"class": "face", "hits": [(1, 0.9, [10, 10, 20, 20]), (4, 0.3, [13, 10, 23, 20])]},
              {"class": "plate", "hits": [(18, 0.5, [50, 50, 90, 60])]}]
    masks, check = plan_masks(tracks, 20, page.HOLD, page.PADDING)
    alone = [page.plan_one(t, 20) for t in tracks]
    together = [[box for first, boxes, _ in alone for m, box in enumerate(boxes, first) if m == n] for n in range(20)]
    assert np.allclose(np.concatenate([m for m in together if m]), np.concatenate([m for m in masks if m]))
    assert [len(m) for m in together] == [len(m) for m in masks]
    assert {first + n for first, _, unsure in alone for n in unsure} == check


def test_stop_while_looking(ask):
    ask("/video", SAMPLE.read_bytes())
    ask("/run", RUN)
    ask("/stop", {})
    assert finish(ask)["state"] == "loaded"


def test_refuses_other_websites_and_bad_input(ask):
    assert ask("/status", Host="evil.example")[0] == 403
    assert ask("/run", RUN, Origin="https://evil.example")[0] == 403
    code, answer = ask("/video", b"not a video")
    assert code == 400 and "not a video" in answer["error"] and ask("/status")[1]["state"] == "empty"
    assert ask("/run", RUN)[0] == ask("/changes", {"blurs": [], "removed": []})[0] == ask("/run", "[1]")[0] == 400
    assert ask("/before.mp4")[0] == ask("/download")[0] == ask("/video")[0] == 404
    ask.job.state = "loaded"
    assert ask("/run", RUN | {"style": "none"})[0] == ask("/run", RUN | {"only": "cat"})[0] == 400


def test_starting_twice_opens_the_running_page(ask, monkeypatch):
    opened = []
    monkeypatch.setattr(page.webbrowser, "open", opened.append)
    monkeypatch.setattr(page.signal, "signal", lambda *_: None)
    monkeypatch.setattr(sys, "argv", ["page.py", "--port", str(ask.port)])
    page.main()
    assert opened == [f"http://127.0.0.1:{ask.port}"]
    with socket.create_server(("127.0.0.1", 0)) as other:
        monkeypatch.setattr(sys, "argv", ["page.py", "--port", str(other.getsockname()[1])])
        with pytest.raises(SystemExit, match="Could not start"):
            page.main()


def test_drawn_box_stays_put_outside_its_positions():
    masks = drawn_boxes([{"start": 0, "end": 3, "points": [[2, 0.5, 0.5, 1, 1]]}], 5, 100, 200)
    assert masks == [[(50, 100, 100, 200)]] * 4 + [[]]


def test_public_demo_is_up_to_date():
    assert (make_demo.DOCS / "index.html").read_text() == make_demo.html(), "run: make demo"
    status, found = (json.loads((make_demo.DOCS / f"{name}.json").read_text()) for name in ("status", "found"))
    assert status["state"] == "ready" and found
    for video in ("before.mp4", "after.mp4"):
        assert len(frames(make_demo.DOCS / video)) == status["total"]
