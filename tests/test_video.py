"""End-to-end runs on small clips made with ffmpeg, covering the awkward files people really have."""

import json
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

import auto_blur
from auto_blur import blur_video, main, probe, read_frames

ROOT = Path(__file__).parent.parent
SAMPLE = ROOT / "assets/sample.mp4"


def ffmpeg(*args):
    subprocess.run(["ffmpeg", "-v", "error", "-y", *map(str, args)], check=True)


def streams(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", path],
                         capture_output=True, check=True, text=True).stdout
    return json.loads(out)


def run(source, tmp_path, **options):
    out = tmp_path / "out.mp4"
    return out, blur_video(source, out, say=lambda _: None, **options)


def frames(path):
    return [f.copy() for f in read_frames(str(path), probe(str(path)))]


@pytest.fixture
def clip(tmp_path):
    """One second with a face in it (Rembrandt, from the sample)."""
    path = tmp_path / "clip.mp4"
    ffmpeg("-ss", 10, "-i", SAMPLE, "-t", 1, "-vf", "scale=960:-2", "-metadata", "title=Home",
           "-metadata", "location=+51.5-0.1/", path)
    return path


def test_blurs_the_face_keeps_the_rest_and_strips_metadata(clip, tmp_path):
    before = clip.read_bytes()
    out, report = run(clip, tmp_path)
    old, new = frames(clip), frames(out)
    assert len(old) == len(new) == report["total_frames"] == 30
    # Rembrandt's face, then a patch of bare wall
    face, wall = (slice(95, 125), slice(475, 510)), (slice(20, 60), slice(30, 200))
    detail = lambda f: np.abs(np.diff(f[face].astype(int), axis=1)).mean()  # noqa: E731
    assert detail(new[15]) < detail(old[15]) / 2
    assert np.abs(new[15][wall].astype(int) - old[15][wall]).mean() < 1.5  # colours survive
    assert clip.read_bytes() == before
    text = json.dumps(streams(out)["format"]["tags"]).lower()
    assert "home" not in text and "51.5" not in text
    assert {s["codec_type"] for s in streams(out)["streams"]} == {"video", "audio"}
    assert not list(tmp_path.glob(".*partial*"))


def test_no_audio_and_odd_size(tmp_path):
    src = tmp_path / "odd.mkv"
    ffmpeg("-f", "lavfi", "-i", "testsrc=s=321x241:d=0.5:r=25", "-c:v", "ffv1", src)
    out, report = run(src, tmp_path)
    video, = streams(out)["streams"]
    assert (video["width"], video["height"]) == (322, 242) and report["total_frames"] in (12, 13)


def test_phone_video_stays_upright(clip, tmp_path):
    src = tmp_path / "phone.mp4"
    # Stored on its side with a "turn me upright" flag, the way phones do it.
    side = tmp_path / "side.mp4"
    ffmpeg("-i", clip, "-vf", "crop=304:540:340:0,transpose=2", side)
    ffmpeg("-display_rotation", -90, "-i", side, "-c", "copy", src)
    info = probe(str(src))
    assert info["height"] > info["width"]
    out, _ = run(src, tmp_path)
    old, new = frames(src)[15], frames(out)[15]
    assert old.shape == new.shape == (540, 304, 3)
    assert np.abs(old[400:].astype(int) - new[400:]).mean() < 3
    face = slice(95, 125), slice(135, 170)
    assert np.abs(np.diff(new[face].astype(int), axis=1)).mean() < np.abs(np.diff(old[face].astype(int), axis=1)).mean() / 2


def test_variable_frame_rate_keeps_length(tmp_path):
    src = tmp_path / "vfr.mp4"
    # 30 fps for a second, then 10 fps for two
    ffmpeg("-f", "lavfi", "-i", "testsrc=s=320x240:d=3:r=30", "-f", "lavfi", "-i", "sine=d=3",
           "-vf", "select='lt(t,1)+not(mod(n,3))'", "-fps_mode", "vfr", src)
    out, _ = run(src, tmp_path)
    assert abs(float(streams(out)["format"]["duration"]) - 3) < 0.15


def test_audio_mp4_cannot_hold_is_converted(tmp_path):
    src = tmp_path / "a.mkv"
    ffmpeg("-f", "lavfi", "-i", "testsrc=s=320x240:d=1", "-f", "lavfi", "-i", "sine=d=1", "-c:a", "pcm_s16le", src)
    out, _ = run(src, tmp_path)
    assert [s["codec_name"] for s in streams(out)["streams"] if s["codec_type"] == "audio"] == ["aac"]


def test_second_track_in_another_format_is_left_out(tmp_path):
    """iPhones store ordinary sound plus a spatial track that ffmpeg cannot decode."""
    src = tmp_path / "two.mov"
    ffmpeg("-f", "lavfi", "-i", "testsrc=s=320x240:d=1", "-f", "lavfi", "-i", "sine=d=1", "-map", "0", "-map", "1", "-map", "1",
           "-c:a:0", "aac", "-c:a:1", "pcm_s16le", src)
    out, report = run(src, tmp_path)
    assert [s["codec_name"] for s in streams(out)["streams"] if s["codec_type"] == "audio"] == ["aac"]
    assert report["audio_tracks_dropped"] == ["pcm_s16le"]


def test_damaged_ending_is_reported(tmp_path, clip):
    src = tmp_path / "cut.ts"
    ffmpeg("-i", clip, "-c", "copy", src)
    data = bytearray(src.read_bytes())
    data[len(data) * 2 // 3:] = np.random.default_rng(0).bytes(len(data) - len(data) * 2 // 3)
    src.write_bytes(data)
    out, report = run(src, tmp_path)
    assert report["total_frames"] > 5 and report["decode_problems"]
    assert len(frames(out)) == report["total_frames"]


def test_failed_write_leaves_nothing_behind(clip, tmp_path, monkeypatch):
    real = auto_blur.read_frames
    calls = []

    def second_read_is_short(*args):
        calls.append(1)
        for i, f in enumerate(real(*args)):
            if len(calls) == 2 and i == 10:
                return
            yield f

    monkeypatch.setattr(auto_blur, "read_frames", second_read_is_short)
    with pytest.raises(RuntimeError):
        run(clip, tmp_path)
    assert [p.name for p in tmp_path.iterdir()] == ["clip.mp4"]


def test_refuses_bad_requests(clip, tmp_path):
    with pytest.raises(ValueError, match="replace the original"):
        blur_video(clip, clip, overwrite=True)
    (tmp_path / "out.mp4").write_text("mine")
    with pytest.raises(ValueError, match="already exists"):
        run(clip, tmp_path)
    (tmp_path / "notes.mp4").write_text("not a video")
    with pytest.raises(SystemExit, match="not a video"):
        main([str(tmp_path / "notes.mp4")])


def test_missing_ffmpeg_is_explained(clip, monkeypatch):
    monkeypatch.setenv("PATH", "")
    with pytest.raises(SystemExit, match="Install ffmpeg"):
        main([str(clip)])


@pytest.mark.skipif(not shutil.which("sandbox-exec"), reason="needs macOS")
def test_works_with_the_network_blocked(clip):
    rule = "(version 1)(allow default)(deny network*)"
    check = [sys.executable, "-c", "import socket; socket.create_connection(('1.1.1.1', 53), 3)"]
    assert subprocess.run(["sandbox-exec", "-p", rule, *check], capture_output=True).returncode  # the block works
    subprocess.run(["sandbox-exec", "-p", rule, sys.executable, ROOT / "auto_blur.py", clip], check=True)
    assert clip.with_name("redacted_clip.mp4").exists()
