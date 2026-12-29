"""The MCP server, run as an assistant would run it, over a real connection."""

import json
import os
import signal
import subprocess
import sys
import time
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.request import Request, urlopen

import anyio
import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

import mcp_server
from auto_blur import probe

ROOT = Path(__file__).parent.parent
SAMPLE = ROOT / "assets/sample.mp4"


@pytest.fixture
def place(tmp_path):
    """An allowed folder with a one-second clip, a private temp folder, and a stand-in browser that notes the address."""
    for name in ("videos", "temp"):
        (tmp_path / name).mkdir()
    subprocess.run(["ffmpeg", "-v", "error", "-ss", "10", "-i", SAMPLE, "-t", "1", "-vf", "scale=960:-2",
                    tmp_path / "videos/clip.mp4"], check=True)
    browser = tmp_path / "browser"
    browser.write_text(f'#!/bin/sh\necho "$1" > "{tmp_path}/opened"\n')
    browser.chmod(0o755)
    return tmp_path


def settings(place):
    return dict(command=sys.executable, args=[str(ROOT / "mcp_server.py"), str(place / "videos")],
                env=os.environ | {"TMPDIR": str(place / "temp"), "BROWSER": str(place / "browser")})


@asynccontextmanager
async def connect(place):
    async with stdio_client(StdioServerParameters(**settings(place))) as streams, ClientSession(*streams) as session:
        await session.initialize()

        async def call(tool, **arguments):
            r = await session.call_tool(tool, arguments)
            return r.is_error, r.content[0].text

        call.session = session
        yield call


async def finish(call):
    for _ in range(300):
        state = json.loads((await call("check_progress"))[1])
        if state["state"] != "working":
            return state
        await anyio.sleep(0.1)
    raise AssertionError("still working")


def test_blur_review_change_and_save(place):
    original = (place / "videos/clip.mp4").read_bytes()

    async def go():
        async with connect(place) as call:
            tools = {t.name for t in (await call.session.list_tools()).tools}
            assert tools == {"start_blur", "check_progress", "open_review_page", "save_video"}
            assert json.loads((await call("check_progress"))[1]) == {"state": "nothing started"}
            assert (await call("save_video"))[0] and (await call("open_review_page"))[0]

            assert not (await call("start_blur", video="clip.mp4"))[0]
            state = await finish(call)
            assert state["state"] == "finished" and state["blurs_made"] and not state["saved"], state
            assert state["length"] == "0:01.0" and "watch the whole video" in state["note"]

            error, text = await call("start_blur", video="clip.mp4")
            assert error and "not been saved" in text

            assert not (await call("open_review_page"))[0]
            for _ in range(50):
                if (place / "opened").exists() and (address := (place / "opened").read_text().strip()):
                    break
                await anyio.sleep(0.1)
            assert b"<title>Video blur</title>" in urlopen(address).read()

            text = (await call("save_video"))[1]
            assert "redacted_clip.mp4" in text and "No changes from the page" in text
            first = (place / "videos/redacted_clip.mp4").read_bytes()
            assert (await finish(call))["saved"]

            # A change made on the page has to be saved again, and goes to a new file.
            blur = {"start": 0, "end": 29, "points": [[0, 0, 0, 0.5, 0.5]]}
            urlopen(Request(f"{address}/changes", json.dumps({"blurs": [blur], "removed": []}).encode(),
                            {"Origin": address})).read()
            assert not (await finish(call))["saved"]
            text = (await call("save_video"))[1]
            assert "redacted_clip_2.mp4" in text and "1 drawn, 0 wrong blurs removed" in text
            assert (place / "videos/redacted_clip.mp4").read_bytes() == first
            assert (place / "videos/redacted_clip_2.mp4").read_bytes() != first
            assert not (await call("start_blur", video="clip.mp4", cover="faces", style="mosaic"))[0]
            await finish(call)
            assert not (await call("start_blur", video="clip.mp4", discard_unsaved=True))[0]

            # A video the user drops on the page can be saved, but its name stays off the assistant's side.
            await finish(call)
            for name in ("mine.mp4", "..%2F..%2Fmi%00ne.mp4"):  # the second tries to leave the folder
                urlopen(Request(f"{address}/video", original, {"Origin": address, "X-Name": name})).read()
                assert (await call("save_video"))[0]  # not blurred yet
                urlopen(Request(f"{address}/run", b'{"only": "", "style": "solid"}', {"Origin": address})).read()
                while json.load(urlopen(f"{address}/status"))["state"] == "running":
                    await anyio.sleep(0.1)
                assert "mine" not in (await call("check_progress"))[1]
                error, text = await call("save_video")
                assert not error and "mine" not in text and str(place / "videos") in text, text

    anyio.run(go)
    assert (place / "videos/clip.mp4").read_bytes() == original
    assert probe(str(place / "videos/redacted_clip.mp4"))["width"] == 960
    assert sorted(p.name for p in (place / "videos").iterdir()) == [
        "clip.mp4", "redacted_clip.mp4", "redacted_clip_2.mp4", "redacted_mine.mp4", "redacted_mine_2.mp4"]
    assert not list((place / "temp").glob("blur-mcp-*"))


def test_opens_only_allowed_videos(place):
    (place / "secret.mp4").write_bytes(SAMPLE.read_bytes())
    (place / "videos/shortcut.mp4").symlink_to(place / "secret.mp4")
    (place / "videos/notes.mp4").write_text("not a video")

    async def go():
        async with connect(place) as call:
            for video in ("../secret.mp4", str(place / "secret.mp4"), "shortcut.mp4", str(place / "missing.mp4")):
                error, text = await call("start_blur", video=video)
                assert error and "Only videos in these folders" in text, video
            for video, why in (("missing.mp4", "no file"), (".", "no file"), ("notes.mp4", "not a video")):
                error, text = await call("start_blur", video=video)
                assert error and why in text, video
            assert (await call("start_blur", video="clip.mp4", style="none"))[0]
            assert json.loads((await call("check_progress"))[1]) == {"state": "nothing started"}

    anyio.run(go)


def test_closing_midway_leaves_nothing_behind(place):
    (place / "videos/long.mp4").write_bytes(SAMPLE.read_bytes())

    async def go():
        async with connect(place) as call:
            await call("start_blur", video="long.mp4")
            error, text = await call("start_blur", video="clip.mp4")
            assert error and "Stop the current video" in text
            assert json.loads((await call("check_progress"))[1])["state"] == "working"
            assert list((place / "temp").glob("blur-mcp-*"))

    anyio.run(go)
    assert not list((place / "temp").glob("blur-mcp-*"))
    assert sorted(p.name for p in (place / "videos").iterdir()) == ["clip.mp4", "long.mp4"]


def test_quitting_cleans_up_and_the_next_start_clears_a_force_quit(place):
    def start():
        p = subprocess.Popen(**{"args": [(s := settings(place))["command"], *s["args"]], "env": s["env"]},
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        for _ in range(200):
            if mine := list((place / "temp").glob(f"blur-mcp-{p.pid}-*")):
                time.sleep(0.5)
                return p, mine[0]
            time.sleep(0.05)
        raise AssertionError("did not start")

    first, left = start()
    first.kill()
    first.wait()
    assert left.exists()
    second, mine = start()
    assert not left.exists() and mine.exists()
    third, other = start()
    assert mine.exists()  # still in use, so not a leftover
    for p in (second, third):
        p.send_signal(signal.SIGTERM)
        p.wait(timeout=5)
    assert not mine.exists() and not other.exists()


def test_clock():
    assert [mcp_server.clock(t) for t in (0, 59.96, 72.34, 3600)] == ["0:00.0", "1:00.0", "1:12.3", "60:00.0"]
